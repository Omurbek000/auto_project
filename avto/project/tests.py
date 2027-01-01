# Тесты проекта (Avto - Car Rental API)
#
# Два типа тестов:
#   TestCase   — тесты моделей (проверка логики прямо на уровне Django-моделей)
#   APITestCase — тесты API-эндпоинтов (отправляют реальные HTTP-запросы)
#
# APITestCase использует JWT-токены: для авторизации в тесте нужно получить
# токены через get_tokens(user) и передать их в заголовке HTTP_AUTHORIZATION.
#
# Запуск:  python manage.py test

import base64
import io
import json
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock
from urllib import error as urlerror

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken

from .models import User, Car, CarImage, CarUnavailableDate, Rental, Payment, Refund, Feedback, Favorite, Chat, ChatMessage, Complaint, VerificationCode, AuditLog
from . import payments as payment_service
from .services import send_email, send_sms, send_email_in_background, send_sms_in_background


def get_tokens(user):
    # Генерирует пару JWT-токенов (access + refresh) для авторизации в тестах.
    # Возвращает словарь, который можно передать в заголовок HTTP_AUTHORIZATION.
    refresh = RefreshToken.for_user(user)
    return {
        'access': str(refresh.access_token),
        'refresh': str(refresh),
    }


def create_test_image():
    # Создаёт валидную картинку в памяти (без файла на диске)
    # для тестов загрузки фотографий (multipart-запросы).
    file = io.BytesIO()
    Image.new('RGB', (100, 100), color='red').save(file, 'jpeg')
    file.seek(0)
    return SimpleUploadedFile('test.jpg', file.read(), content_type='image/jpeg')


def create_large_test_image():
    # Большая валидная картинка (BMP ~6.75 МБ) для проверки лимита размера файла
    file = io.BytesIO()
    Image.new('RGB', (1500, 1500), color='red').save(file, 'BMP')
    file.seek(0)
    return SimpleUploadedFile('big.bmp', file.read(), content_type='image/bmp')


class TempMediaMixin:
    # На время тестов класса media складывается во временную папку,
    # чтобы не засорять avto/media загруженными файлами.
    @classmethod
    def setUpClass(cls):
        cls._temp_media = tempfile.mkdtemp()
        cls._media_override = override_settings(MEDIA_ROOT=cls._temp_media)
        cls._media_override.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls._media_override.disable()
        shutil.rmtree(cls._temp_media, ignore_errors=True)


class UserModelTests(TestCase):
    # Тесты модели User: роли (renter/owner), вычисляемые поля (возраст, стаж)
    def test_create_renter(self):
        user = User.objects.create_user(username='renter1', password='pass123', email='r@t.com')
        self.assertTrue(user.is_renter)
        self.assertFalse(user.is_owner)
        self.assertFalse(user.is_staff)

    def test_create_owner(self):
        user = User.objects.create_user(username='owner1', password='pass123', is_owner=True)
        self.assertTrue(user.is_renter)
        self.assertTrue(user.is_owner)

    def test_age_property(self):
        user = User.objects.create_user(username='u1', password='pass123', date_of_birth=date(2000, 6, 15))
        expected = date.today().year - 2000 - ((date.today().month, date.today().day) < (6, 15))
        self.assertEqual(user.age, expected)

    def test_age_none(self):
        user = User.objects.create_user(username='u2', password='pass123')
        self.assertIsNone(user.age)

    def test_driving_experience(self):
        user = User.objects.create_user(username='u3', password='pass123', driving_license_date=date(2020, 1, 1))
        expected = max(0, date.today().year - 2020)
        self.assertEqual(user.driving_experience, expected)

    def test_str(self):
        user = User.objects.create_user(username='testuser', password='pass123')
        self.assertEqual(str(user), 'testuser')

    def test_email_unique_case_insensitive_at_db_level(self):
        User.objects.create_user(username='e1', password='pass123', email='Dup@T.com')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                User.objects.create_user(username='e2', password='pass123', email='dup@t.com')

    def test_blank_emails_allowed_for_multiple_users(self):
        User.objects.create_user(username='blank1', password='pass123')
        User.objects.create_user(username='blank2', password='pass123')
        self.assertEqual(User.objects.filter(email='').count(), 2)


class CarModelTests(TestCase):
    # Тесты модели Car: создание, средний рейтинг из отзывов, __str__

    def setUp(self):
        # Общий владелец для всех тестов класса
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True)

    def test_create_car(self):
        car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='Nice car', location='Moscow'
        )
        self.assertEqual(str(car), 'Toyota Camry (2020)')
        self.assertTrue(car.is_available)

    def test_average_rating_no_feedback(self):
        car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='Nice car', location='Moscow'
        )
        self.assertIsNone(car.average_rating)

    def test_average_rating_with_feedback(self):
        car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='Nice car', location='Moscow'
        )
        renter1 = User.objects.create_user(username='renter1', password='pass123')
        renter2 = User.objects.create_user(username='renter2', password='pass123')
        rental1 = Rental.objects.create(
            car=car, renter=renter1, start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 5), total_price=250, status='completed'
        )
        rental2 = Rental.objects.create(
            car=car, renter=renter2, start_date=date(2024, 2, 1),
            end_date=date(2024, 2, 5), total_price=250, status='completed'
        )
        Feedback.objects.create(rental=rental1, feedback_type='car', author=renter1, rating=4, comment='Good')
        Feedback.objects.create(rental=rental2, feedback_type='car', author=renter2, rating=5, comment='Great')
        self.assertEqual(car.average_rating, 4.5)

    def test_average_rating_ignores_renter_feedback(self):
        # Отзыв на арендатора (feedback_type='renter') не должен влиять
        # на рейтинг автомобиля
        car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='Nice car', location='Moscow'
        )
        renter = User.objects.create_user(username='renter1', password='pass123')
        rental = Rental.objects.create(
            car=car, renter=renter, start_date=date(2024, 1, 1),
            end_date=date(2024, 1, 5), total_price=250, status='completed'
        )
        Feedback.objects.create(rental=rental, feedback_type='renter', author=self.owner, rating=1, comment='Bad renter')
        self.assertIsNone(car.average_rating)
        self.assertEqual(car.feedbacks_count, 0)

    def test_car_ordering(self):
        Car.objects.create(
            owner=self.owner, brand='A', model_name='A', year=2020,
            fuel_type='petrol', transmission='auto', mileage=0,
            price_per_day=10, description='', location='Moscow'
        )
        Car.objects.create(
            owner=self.owner, brand='B', model_name='B', year=2020,
            fuel_type='petrol', transmission='auto', mileage=0,
            price_per_day=10, description='', location='Moscow'
        )
        self.assertEqual(Car.objects.count(), 2)


class RentalModelTests(TestCase):
    # Тесты модели Rental: создание аренды и статус по умолчанию (pending)

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True)
        self.renter = User.objects.create_user(username='renter', password='pass123')
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )

    def test_create_rental(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date(2025, 1, 1), end_date=date(2025, 1, 5),
            total_price=250, status='pending'
        )
        self.assertEqual(str(rental), 'renter → Toyota Camry (2020) (pending)')

    def test_rental_default_status(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date(2025, 1, 1), end_date=date(2025, 1, 5),
            total_price=250
        )
        self.assertEqual(rental.status, 'pending')


class AuthAPITests(APITestCase):
    # Тесты авторизации: регистрация, логин, логаут, обновление JWT-токена
    def test_register(self):
        data = {'username': 'newuser', 'email': 'new@t.com', 'password': 'testpass123', 'is_owner': True}
        response = self.client.post(reverse('register'), data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('username', response.data)
        self.assertTrue(User.objects.filter(username='newuser').exists())

    def test_register_duplicate_email(self):
        User.objects.create_user(username='existing', email='dup@t.com', password='pass123')
        data = {'username': 'newuser', 'email': 'dup@t.com', 'password': 'testpass123'}
        response = self.client.post(reverse('register'), data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_register_weak_password_rejected(self):
        data = {'username': 'newuser', 'email': 'new@t.com', 'password': '12345678'}
        response = self.client.post(reverse('register'), data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username='newuser').exists())

    def test_login_success(self):
        User.objects.create_user(username='testuser', password='testpass123', email='t@t.com')
        response = self.client.post(reverse('login'), {'username': 'testuser', 'password': 'testpass123'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)

    def test_login_returns_is_staff(self):
        # Фронтенду нужен is_staff, чтобы заредиректить админа на /admin/dashboard/
        admin = User.objects.create_user(username='admin', password='testpass123', email='a@t.com', is_staff=True)
        response = self.client.post(reverse('login'), {'username': 'admin', 'password': 'testpass123'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['user']['is_staff'])
        self.assertEqual(response.data['user']['is_owner'], False)

    def test_login_wrong_password(self):
        User.objects.create_user(username='testuser', password='testpass123', email='t@t.com')
        response = self.client.post(reverse('login'), {'username': 'testuser', 'password': 'wrong'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_login_wrong_username(self):
        response = self.client.post(reverse('login'), {'username': 'nouser', 'password': 'testpass123'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_logout(self):
        user = User.objects.create_user(username='testuser', password='testpass123', email='t@t.com')
        tokens = get_tokens(user)
        response = self.client.post(reverse('logout'), {'refresh': tokens['refresh']},
                                    HTTP_AUTHORIZATION=f'Bearer {tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_205_RESET_CONTENT)

    def test_logout_invalid_token(self):
        user = User.objects.create_user(username='testuser', password='testpass123', email='t@t.com')
        tokens = get_tokens(user)
        response = self.client.post(reverse('logout'), {'refresh': 'invalidtoken'},
                                    HTTP_AUTHORIZATION=f'Bearer {tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_token_refresh(self):
        user = User.objects.create_user(username='testuser', password='testpass123', email='t@t.com')
        tokens = get_tokens(user)
        response = self.client.post(reverse('token_refresh'), {'refresh': tokens['refresh']})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)

    def test_token_refresh_rotates_refresh_token(self):
        # Бэкенд настроен на ротацию: старый refresh попадает в blacklist,
        # новый — работает. Фронтенд обязан сохранять новый refresh.
        user = User.objects.create_user(username='testuser', password='testpass123', email='t@t.com')
        tokens = get_tokens(user)
        response = self.client.post(reverse('token_refresh'), {'refresh': tokens['refresh']})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotEqual(response.data['refresh'], tokens['refresh'])
        # Повтор со старым refresh отклоняется
        old_response = self.client.post(reverse('token_refresh'), {'refresh': tokens['refresh']})
        self.assertEqual(old_response.status_code, status.HTTP_401_UNAUTHORIZED)
        # Новый refresh рабочий
        new_response = self.client.post(reverse('token_refresh'), {'refresh': response.data['refresh']})
        self.assertEqual(new_response.status_code, status.HTTP_200_OK)

    def test_login_inactive_user_rejected(self):
        # Заблокированный пользователь не должен получать токены
        User.objects.create_user(username='blocked', password='testpass123', email='b@t.com', is_active=False)
        response = self.client.post(reverse('login'), {'username': 'blocked', 'password': 'testpass123'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertNotIn('access', response.data)


class UserProfileAPITests(APITestCase):
    # Тесты профиля: получение своих данных, редактирование,
    # запрет на редактирование чужого профиля (404)

    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='testpass123', email='t@t.com')
        self.tokens = get_tokens(self.user)

    def test_get_profile(self):
        response = self.client.get(reverse('users_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['username'], 'testuser')

    def test_get_profile_unauthorized(self):
        response = self.client.get(reverse('users_list'))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_update_profile(self):
        response = self.client.patch(f'/users/{self.user.id}/',
                                     {'first_name': 'John'},
                                     HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['first_name'], 'John')

    def test_update_other_user_profile(self):
        other = User.objects.create_user(username='other', password='pass123', email='o@t.com')
        response = self.client.patch(f'/users/{other.id}/',
                                     {'first_name': 'Hacker'},
                                     HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_update_profile_cannot_set_verification_flags(self):
        # Флаги подтверждения нельзя выставить себе через PATCH профиля
        response = self.client.patch(f'/users/{self.user.id}/',
                                     {'is_verified': True, 'email_verified': True, 'phone_verified': True},
                                     HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_verified)
        self.assertFalse(self.user.email_verified)
        self.assertFalse(self.user.phone_verified)

    def test_update_profile_duplicate_email_rejected(self):
        User.objects.create_user(username='other', password='pass123', email='busy@t.com')
        response = self.client.patch(f'/users/{self.user.id}/',
                                     {'email': 'BUSY@t.com'},
                                     HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('email', response.data)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 't@t.com')

    def test_update_profile_same_email_allowed(self):
        response = self.client.patch(f'/users/{self.user.id}/',
                                     {'email': 'T@T.com'},
                                     HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 't@t.com')


class CarAPITests(APITestCase):
    # Тесты CRUD автомобилей: создание (только owner), редактирование (только владелец),
    # поиск, фильтрация, удаление

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', email='o@t.com', is_owner=True)
        self.renter = User.objects.create_user(username='renter', password='pass123', email='r@t.com')
        self.owner_tokens = get_tokens(self.owner)
        self.renter_tokens = get_tokens(self.renter)
        self.car_data = {
            'brand': 'Toyota', 'model_name': 'Camry', 'year': 2020,
            'fuel_type': 'petrol', 'transmission': 'auto', 'mileage': 50000,
            'price_per_day': 50, 'description': 'Nice car', 'location': 'Moscow'
        }
        self.car = Car.objects.create(owner=self.owner, **self.car_data)

    def test_list_cars(self):
        response = self.client.get(reverse('car_list'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_create_car_as_owner(self):
        response = self.client.post(reverse('car_list'), self.car_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_car_as_renter(self):
        response = self.client.post(reverse('car_list'), self.car_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_create_car_unauthorized(self):
        response = self.client.post(reverse('car_list'), self.car_data, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_owner_cars_list(self):
        response = self.client.get(reverse('car_owner_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['description'], 'Nice car')

    def test_create_car_saves_description(self):
        # Раньше сериализатор молча выбрасывал description — машина создавалась пустой
        data = {**self.car_data, 'description': 'Просторный седан'}
        response = self.client.post(reverse('car_list'), data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['description'], 'Просторный седан')
        car = Car.objects.get(id=response.data['id'])
        self.assertEqual(car.description, 'Просторный седан')

    def test_update_own_car(self):
        response = self.client.patch(f'/car/{self.car.id}/', {'price_per_day': 100},
                                     HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_update_other_car(self):
        other_owner = User.objects.create_user(username='owner2', password='pass123', is_owner=True)
        other_tokens = get_tokens(other_owner)
        response = self.client.patch(f'/car/{self.car.id}/', {'price_per_day': 100},
                                     HTTP_AUTHORIZATION=f'Bearer {other_tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_delete_own_car(self):
        car = Car.objects.create(owner=self.owner, brand='BMW', model_name='X5', year=2021,
                                 fuel_type='diesel', transmission='auto', mileage=0,
                                 price_per_day=100, description='', location='Moscow')
        response = self.client.delete(f'/car/{car.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_search_cars(self):
        Car.objects.create(owner=self.owner, brand='BMW', model_name='X5', year=2021,
                           fuel_type='diesel', transmission='auto', mileage=30000,
                           price_per_day=100, description='Luxury SUV', location='SPB')
        response = self.client.get(f'{reverse("car_list")}?search=BMW')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(len(response.data['results']), 1)

    def test_filter_by_fuel(self):
        response = self.client.get(f'{reverse("car_list")}?fuel_type=petrol')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_car_detail(self):
        response = self.client.get(f'/car/{self.car.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['brand'], 'Toyota')

    def test_car_detail_not_found(self):
        response = self.client.get('/car/99999/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class CarImageAPITests(TempMediaMixin, APITestCase):
    # Тесты загрузки фотографий: одиночная, массовая (bulk), удаление.
    # Проверяется, что чужие пользователи не могут загружать/удалять фото

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True)
        self.renter = User.objects.create_user(username='renter', password='pass123')
        self.owner_tokens = get_tokens(self.owner)
        self.renter_tokens = get_tokens(self.renter)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )

    def test_upload_image(self):
        img = create_test_image()
        response = self.client.post(reverse('car_image_upload'),
                                    {'car_id': self.car.id, 'image': img},
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='multipart')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_upload_image_not_owner(self):
        img = create_test_image()
        response = self.client.post(reverse('car_image_upload'),
                                    {'car_id': self.car.id, 'image': img},
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_bulk_upload_images(self):
        img1 = create_test_image()
        img2 = create_test_image()
        response = self.client.post(reverse('car_image_bulk_upload'),
                                    {'car_id': self.car.id, 'images': [img1, img2]},
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='multipart')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(response.data), 2)

    def test_first_upload_becomes_main(self):
        # Первое загруженное фото автоматически становится основным (is_main=True)
        img = create_test_image()
        response = self.client.post(reverse('car_image_upload'),
                                    {'car_id': self.car.id, 'image': img},
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='multipart')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(CarImage.objects.get(id=response.data['id']).is_main)

    def test_set_main_image(self):
        img1 = CarImage.objects.create(car=self.car, image=create_test_image())
        img2 = CarImage.objects.create(car=self.car, image=create_test_image())
        # Делаем второе фото основным — флаг должен перейти с первого на второе
        response = self.client.post(f'/car/image/{img2.id}/set-main/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_main'])
        img1.refresh_from_db()
        img2.refresh_from_db()
        self.assertFalse(img1.is_main)
        self.assertTrue(img2.is_main)

    def test_set_main_image_not_owner(self):
        other = User.objects.create_user(username='other2', password='pass123')
        other_tokens = get_tokens(other)
        img = CarImage.objects.create(car=self.car, image=create_test_image())
        response = self.client.post(f'/car/image/{img.id}/set-main/',
                                    HTTP_AUTHORIZATION=f'Bearer {other_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_image(self):
        car_image = CarImage.objects.create(car=self.car, image=create_test_image())
        response = self.client.delete(f'/car/image/{car_image.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_delete_image_not_owner(self):
        car_image = CarImage.objects.create(car=self.car, image=create_test_image())
        response = self.client.delete(f'/car/image/{car_image.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_upload_oversized_image_rejected(self):
        # Файл больше 5 МБ не должен приниматься
        img = create_large_test_image()
        self.assertGreater(img.size, 5 * 1024 * 1024)
        response = self.client.post(reverse('car_image_upload'),
                                    {'car_id': self.car.id, 'image': img},
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(CarImage.objects.filter(car=self.car).count(), 0)

    def test_upload_image_limit(self):
        # Не больше 10 фото на автомобиль
        for _ in range(10):
            CarImage.objects.create(car=self.car, image=create_test_image())
        img = create_test_image()
        response = self.client.post(reverse('car_image_upload'),
                                    {'car_id': self.car.id, 'image': img},
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(CarImage.objects.filter(car=self.car).count(), 10)

    def test_bulk_upload_limit(self):
        # Массовая загрузка тоже не должна превышать лимит в 10 фото
        for _ in range(9):
            CarImage.objects.create(car=self.car, image=create_test_image())
        img1 = create_test_image()
        img2 = create_test_image()
        response = self.client.post(reverse('car_image_bulk_upload'),
                                    {'car_id': self.car.id, 'images': [img1, img2]},
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='multipart')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(CarImage.objects.filter(car=self.car).count(), 9)


@override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
class RentalAPITests(APITestCase):
    # Тесты аренды: создание заявки, проверка дат, пересечение броней,
    # подтверждение/отклонение/завершение владельцем или арендатором

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True, email='o@t.com')
        self.renter = User.objects.create_user(
            username='renter', password='pass123', email='r@t.com',
            date_of_birth=date(1990, 1, 1),
            driving_license_date=date(2015, 1, 1),
            is_verified=True,
        )
        self.owner_tokens = get_tokens(self.owner)
        self.renter_tokens = get_tokens(self.renter)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )
        self.rental_data = {
            'car_id': self.car.id,
            'start_date': (date.today() + timedelta(days=30)).isoformat(),
            'end_date': (date.today() + timedelta(days=35)).isoformat(),
        }

    def test_create_rental(self):
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_rental_unverified_renter_rejected(self):
        self.renter.is_verified = False
        self.renter.save(update_fields=['is_verified'])
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('detail', response.data)
        self.assertEqual(Rental.objects.count(), 0)

    def test_create_rental_underage_renter_rejected(self):
        self.renter.date_of_birth = date(2015, 1, 1)
        self.renter.save(update_fields=['date_of_birth'])
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('date_of_birth', response.data)
        self.assertEqual(Rental.objects.count(), 0)

    def test_create_rental_without_birth_date_rejected(self):
        self.renter.date_of_birth = None
        self.renter.save(update_fields=['date_of_birth'])
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('date_of_birth', response.data)

    def test_create_rental_without_driving_license_date_rejected(self):
        self.renter.driving_license_date = None
        self.renter.save(update_fields=['driving_license_date'])
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('driving_license_date', response.data)

    def test_create_rental_insufficient_driving_experience_rejected(self):
        self.car.min_driving_experience = 15
        self.car.save(update_fields=['min_driving_experience'])
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('driving_license_date', response.data)

    def test_create_rental_age_checked_at_start_date(self):
        # На дату начала аренды до 21 года ещё несколько дней — бронь отклоняется,
        # даже если на сегодня возраст уже подходит
        start = date.today() + timedelta(days=5)
        self.car.min_age = 21
        self.car.save(update_fields=['min_age'])
        self.renter.date_of_birth = date(start.year - 21, start.month, start.day) + timedelta(days=1)
        self.renter.save(update_fields=['date_of_birth'])
        data = {
            **self.rental_data,
            'start_date': start.isoformat(),
            'end_date': (start + timedelta(days=5)).isoformat(),
        }
        response = self.client.post(reverse('rental_list'), data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('date_of_birth', response.data)

    def test_create_rental_unauthorized(self):
        response = self.client.post(reverse('rental_list'), self.rental_data, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_create_rental_past_date(self):
        data = {**self.rental_data, 'start_date': (date.today() - timedelta(days=1)).isoformat()}
        response = self.client.post(reverse('rental_list'), data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_confirm_rental(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        response = self.client.post(f'/rental/{rental.id}/confirm/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rental.refresh_from_db()
        self.assertEqual(rental.status, 'confirmed')

    def test_confirm_not_owner(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        response = self.client.post(f'/rental/{rental.id}/confirm/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_reject_rental(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        response = self.client.post(f'/rental/{rental.id}/reject/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rental.refresh_from_db()
        self.assertEqual(rental.status, 'canceled')

    def test_complete_rental(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() - timedelta(days=5),
            end_date=date.today() - timedelta(days=1),
            total_price=300, status='active'
        )
        response = self.client.post(f'/rental/{rental.id}/complete/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rental.refresh_from_db()
        self.assertEqual(rental.status, 'completed')

    def test_complete_rental_not_renter(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() - timedelta(days=5),
            end_date=date.today() - timedelta(days=1),
            total_price=300, status='active'
        )
        response = self.client.post(f'/rental/{rental.id}/complete/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_start_rental(self):
        # confirmed → active: арендатор начинает аренду (раньше этого перехода не было)
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='confirmed'
        )
        response = self.client.post(f'/rental/{rental.id}/start/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rental.refresh_from_db()
        self.assertEqual(rental.status, 'active')

    def test_start_rental_not_renter(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='confirmed'
        )
        response = self.client.post(f'/rental/{rental.id}/start/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_start_rental_wrong_status(self):
        # Нельзя начать аренду, пока она не подтверждена
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        response = self.client.post(f'/rental/{rental.id}/start/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_full_rental_lifecycle(self):
        # Полный путь: создание → подтверждение → начало → завершение.
        # Без эндпоинта start/ дойти до completed было невозможно.
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        rental_id = response.data['id']

        response = self.client.post(f'/rental/{rental_id}/confirm/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'confirmed')

        response = self.client.post(f'/rental/{rental_id}/start/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'active')

        response = self.client.post(f'/rental/{rental_id}/complete/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'completed')

    def test_create_rental_other_dates_while_booked(self):
        # Машина уже занята 28-32, но мы бронируем 35-38 — раньше это
        # падало, т.к. car_id фильтровался по is_available=True
        Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=28),
            end_date=date.today() + timedelta(days=32),
            total_price=250, status='confirmed'
        )
        data = {
            'car_id': self.car.id,
            'start_date': (date.today() + timedelta(days=35)).isoformat(),
            'end_date': (date.today() + timedelta(days=38)).isoformat(),
        }
        response = self.client.post(reverse('rental_list'), data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_extend_rental_conflicts_with_other_booking(self):
        # Сценарий: A занял 30-35, B забронировал 35-36. A пытается продлить
        # аренду до 38 через PATCH → конфликт с бронью B → 400.
        rental_a = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='confirmed'
        )
        renter_b = User.objects.create_user(username='renter_b', password='pass123')
        Rental.objects.create(
            car=self.car, renter=renter_b,
            start_date=date.today() + timedelta(days=35),
            end_date=date.today() + timedelta(days=36),
            total_price=100, status='pending'
        )
        response = self.client.patch(f'/rental/{rental_a.id}/',
                                     {'end_date': (date.today() + timedelta(days=38)).isoformat()},
                                     HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        rental_a.refresh_from_db()
        self.assertEqual(rental_a.end_date, date.today() + timedelta(days=35))

    def test_extend_rental_free_dates(self):
        # Продление на свободные даты проходит и цена пересчитывается:
        # 30-35 (6 дней × 50 = 300) → 30-38 (9 дней × 50 = 450)
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='confirmed'
        )
        response = self.client.patch(f'/rental/{rental.id}/',
                                     {'end_date': (date.today() + timedelta(days=38)).isoformat()},
                                     HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rental.refresh_from_db()
        self.assertEqual(rental.end_date, date.today() + timedelta(days=38))
        self.assertEqual(rental.total_price, 450)

    def test_rental_status_and_price_not_editable_via_patch(self):
        # Статус и цену через PATCH поменять нельзя: статус — только через
        # /confirm/, /reject/, /start/, /complete/, цена — автоматический расчёт
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        response = self.client.patch(f'/rental/{rental.id}/',
                                     {'status': 'completed', 'total_price': 1},
                                     HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rental.refresh_from_db()
        self.assertEqual(rental.status, 'pending')
        self.assertEqual(rental.total_price, 300)

    def test_rental_creation_locks_car_row(self):
        # Проверка, что при создании аренды строка машины блокируется
        # select_for_update() — защита от двойного бронирования при гонке.
        with mock.patch.object(Car.objects, 'select_for_update',
                               wraps=Car.objects.select_for_update) as mock_lock:
            response = self.client.post(reverse('rental_list'), self.rental_data,
                                        HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                        format='json')
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertTrue(mock_lock.called)

    def test_atomic_requests_enabled(self):
        # select_for_update требует, чтобы запрос выполнялся в одной транзакции.
        # Если ATOMIC_REQUESTS выключили, защита от гонки перестанет работать.
        from django.conf import settings
        self.assertTrue(settings.DATABASES['default'].get('ATOMIC_REQUESTS'))

    def test_create_rental_overlapping_dates(self):
        Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=28),
            end_date=date.today() + timedelta(days=32),
            total_price=250, status='confirmed'
        )
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rental_price_hidden_from_admin(self):
        # Админ не видит цены аренды (финансы пользователей анонимны)
        admin = User.objects.create_user(username='admin', password='pass123', is_staff=True)
        admin_tokens = get_tokens(admin)
        Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        response = self.client.get(reverse('rental_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {admin_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn('total_price', response.data['results'][0])

    def test_rental_price_visible_to_participants(self):
        # Участник (арендатор) видит цену своей аренды
        Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        response = self.client.get(reverse('rental_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_price', response.data['results'][0])

    def test_create_rental_own_car_forbidden(self):
        # Владелец не может арендовать собственную машину
        response = self.client.post(reverse('rental_list'), self.rental_data,
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Rental.objects.count(), 0)

    def test_patch_dates_completed_rental_forbidden(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() - timedelta(days=5),
            total_price=300, status='completed'
        )
        response = self.client.patch(f'/rental/{rental.id}/',
                                     {'end_date': (date.today() - timedelta(days=1)).isoformat()},
                                     HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        rental.refresh_from_db()
        self.assertEqual(rental.end_date, date.today() - timedelta(days=5))

    def test_patch_dates_canceled_rental_forbidden(self):
        rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='canceled'
        )
        response = self.client.patch(f'/rental/{rental.id}/',
                                     {'start_date': (date.today() + timedelta(days=40)).isoformat(),
                                      'end_date': (date.today() + timedelta(days=45)).isoformat()},
                                     HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                     format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        rental.refresh_from_db()
        self.assertEqual(rental.start_date, date.today() + timedelta(days=30))

    def test_delete_rental_recalculates_car_availability(self):
        rental1 = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        self.car.refresh_from_db()
        self.assertFalse(self.car.is_available)

        rental2 = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=40),
            end_date=date.today() + timedelta(days=45),
            total_price=300, status='confirmed'
        )
        # Удаляем первую аренду, но вторая ещё активна — машина остаётся занятой
        response = self.client.delete(f'/rental/{rental1.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.car.refresh_from_db()
        self.assertFalse(self.car.is_available)
        # Удаляем последнюю активную аренду — машина снова доступна
        response = self.client.delete(f'/rental/{rental2.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.car.refresh_from_db()
        self.assertTrue(self.car.is_available)


class FeedbackAPITests(APITestCase):
    # Тесты отзывов: создание (только участники завершённой аренды),
    # запрет дублей и удаление (только автор или админ)

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True, email='o@t.com')
        self.renter = User.objects.create_user(username='renter', password='pass123', email='r@t.com')
        self.owner_tokens = get_tokens(self.owner)
        self.renter_tokens = get_tokens(self.renter)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )
        self.rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() - timedelta(days=10),
            end_date=date.today() - timedelta(days=5),
            total_price=300, status='completed'
        )

    def test_create_feedback_car(self):
        response = self.client.post(reverse('feedbacks-list'), {
            'rental_id': self.rental.id, 'feedback_type': 'car',
            'rating': 5, 'comment': 'Excellent!'
        }, HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_feedback_renter(self):
        response = self.client.post(reverse('feedbacks-list'), {
            'rental_id': self.rental.id, 'feedback_type': 'renter',
            'rating': 4, 'comment': 'Good renter'
        }, HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_feedback_not_participant(self):
        stranger = User.objects.create_user(username='stranger', password='pass123', email='s@t.com')
        stranger_tokens = get_tokens(stranger)
        response = self.client.post(reverse('feedbacks-list'), {
            'rental_id': self.rental.id, 'feedback_type': 'car',
            'rating': 5, 'comment': 'Hack'
        }, HTTP_AUTHORIZATION=f'Bearer {stranger_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_feedback_not_completed(self):
        active_rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today(), end_date=date.today() + timedelta(days=3),
            total_price=200, status='active'
        )
        response = self.client.post(reverse('feedbacks-list'), {
            'rental_id': active_rental.id, 'feedback_type': 'car',
            'rating': 5, 'comment': 'Too soon'
        }, HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_feedback(self):
        Feedback.objects.create(rental=self.rental, feedback_type='car', author=self.renter, rating=5, comment='Nice')
        response = self.client.post(reverse('feedbacks-list'), {
            'rental_id': self.rental.id, 'feedback_type': 'car',
            'rating': 4, 'comment': 'Duplicate'
        }, HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_feedback_by_author(self):
        # Автор отзыва может удалить свой отзыв
        fb = Feedback.objects.create(rental=self.rental, feedback_type='car', author=self.renter, rating=5, comment='Nice')
        response = self.client.delete(f'/feedback/{fb.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Feedback.objects.filter(id=fb.id).exists())

    def test_delete_feedback_not_author(self):
        # Участник аренды, но НЕ автор (владелец машины) не может удалить чужой отзыв
        fb = Feedback.objects.create(rental=self.rental, feedback_type='car', author=self.renter, rating=5, comment='Nice')
        response = self.client.delete(f'/feedback/{fb.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Feedback.objects.filter(id=fb.id).exists())

    def test_delete_feedback_by_admin(self):
        # Администратор может удалить любой отзыв
        admin = User.objects.create_user(username='admin', password='pass123', is_staff=True)
        admin_tokens = get_tokens(admin)
        fb = Feedback.objects.create(rental=self.rental, feedback_type='car', author=self.renter, rating=5, comment='Nice')
        response = self.client.delete(f'/feedback/{fb.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {admin_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_update_feedback_not_author(self):
        # Участник аренды, но НЕ автор (владелец машины) не может редактировать чужой отзыв
        fb = Feedback.objects.create(rental=self.rental, feedback_type='car', author=self.renter, rating=5, comment='Nice')
        response = self.client.patch(f'/feedback/{fb.id}/', {'rating': 1},
                                     HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        fb.refresh_from_db()
        self.assertEqual(fb.rating, 5)

    def test_update_feedback_by_author(self):
        # Автор может обновить рейтинг и комментарий своего отзыва
        fb = Feedback.objects.create(rental=self.rental, feedback_type='car', author=self.renter, rating=5, comment='Nice')
        response = self.client.patch(f'/feedback/{fb.id}/', {'rating': 4, 'comment': 'Updated'},
                                     HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        fb.refresh_from_db()
        self.assertEqual(fb.rating, 4)
        self.assertEqual(fb.comment, 'Updated')

    def test_update_feedback_cannot_switch_to_non_completed_rental(self):
        # При PATCH нельзя подменить аренду на незавершённую — иначе проверка
        # статуса пропускается и отзыв привязывается к активной аренде
        fb = Feedback.objects.create(rental=self.rental, feedback_type='car', author=self.renter, rating=5, comment='Nice')
        active_rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today(), end_date=date.today() + timedelta(days=2),
            total_price=100, status='active'
        )
        response = self.client.patch(f'/feedback/{fb.id}/', {'rental_id': active_rental.id},
                                     HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        fb.refresh_from_db()
        self.assertEqual(fb.rental_id, self.rental.id)

    def test_update_feedback_cannot_change_type_to_foreign(self):
        # Нельзя поменять тип отзыва на «о водителе», если автор — арендатор
        fb = Feedback.objects.create(rental=self.rental, feedback_type='car', author=self.renter, rating=5, comment='Nice')
        response = self.client.patch(f'/feedback/{fb.id}/', {'feedback_type': 'renter'},
                                     HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        fb.refresh_from_db()
        self.assertEqual(fb.feedback_type, 'car')


class FavoriteAPITests(APITestCase):
    # Тесты избранного: добавление, запрет дублей, список, удаление

    def setUp(self):
        self.user = User.objects.create_user(username='user', password='pass123')
        self.tokens = get_tokens(self.user)
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )

    def test_add_favorite(self):
        response = self.client.post(reverse('favorites_list'), {'car_id': self.car.id},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_add_duplicate_favorite(self):
        Favorite.objects.create(user=self.user, car=self.car)
        response = self.client.post(reverse('favorites_list'), {'car_id': self.car.id},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_list_favorites(self):
        Favorite.objects.create(user=self.user, car=self.car)
        response = self.client.get(reverse('favorites_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)

    def test_delete_favorite(self):
        fav = Favorite.objects.create(user=self.user, car=self.car)
        response = self.client.delete(f'/favorites/{fav.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)


class ChatAPITests(APITestCase):
    # Тесты чата: список чатов участника, детали чата, отправка сообщений
    # (и запрет писать тем, кто не участвует в аренде)

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True, email='o@t.com')
        self.renter = User.objects.create_user(username='renter', password='pass123', email='r@t.com')
        self.owner_tokens = get_tokens(self.owner)
        self.renter_tokens = get_tokens(self.renter)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )
        self.rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='pending'
        )
        self.chat = self.rental.chat
        cache.clear()

    def test_list_chats(self):
        response = self.client.get(reverse('chat_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)

    def test_send_message(self):
        response = self.client.post(reverse('chat_message_create'),
                                    {'chat_id': self.chat.id, 'message': 'Hello!'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    @mock.patch.dict(ScopedRateThrottle.THROTTLE_RATES, {'chat_message': '2/min'})
    def test_send_message_rate_limited(self):
        cache.clear()
        for _ in range(2):
            response = self.client.post(reverse('chat_message_create'),
                                        {'chat_id': self.chat.id, 'message': 'Hello!'},
                                        HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                        format='json')
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        response = self.client.post(reverse('chat_message_create'),
                                    {'chat_id': self.chat.id, 'message': 'Too many'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        cache.clear()

    def test_send_message_not_participant(self):
        stranger = User.objects.create_user(username='stranger', password='pass123', email='s@t.com')
        stranger_tokens = get_tokens(stranger)
        response = self.client.post(reverse('chat_message_create'),
                                    {'chat_id': self.chat.id, 'message': 'Spam'},
                                    HTTP_AUTHORIZATION=f'Bearer {stranger_tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_chat_detail(self):
        response = self.client.get(f'/chat/{self.chat.id}/',
                                   HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('messages', response.data)

    def test_mark_messages_read(self):
        ChatMessage.objects.create(chat=self.chat, sender=self.renter, message='Hi')
        response = self.client.post(f'/chat/{self.chat.id}/read/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated'], 1)
        self.assertTrue(ChatMessage.objects.get().is_read)

    def test_mark_read_only_other_party_messages(self):
        # Прочитанными помечаются сообщения собеседника, свои — нет
        ChatMessage.objects.create(chat=self.chat, sender=self.renter, message='from renter')
        ChatMessage.objects.create(chat=self.chat, sender=self.owner, message='own message')
        response = self.client.post(f'/chat/{self.chat.id}/read/',
                                    HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        msgs = ChatMessage.objects.all()
        self.assertTrue(msgs.get(sender=self.renter).is_read)
        self.assertFalse(msgs.get(sender=self.owner).is_read)

    def test_mark_read_not_participant(self):
        stranger = User.objects.create_user(username='stranger2', password='pass123')
        stranger_tokens = get_tokens(stranger)
        response = self.client.post(f'/chat/{self.chat.id}/read/',
                                    HTTP_AUTHORIZATION=f'Bearer {stranger_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class ComplaintAPITests(APITestCase):
    # Тесты жалоб: создание, список своих жалоб, обязательная авторизация

    def setUp(self):
        self.user = User.objects.create_user(username='user', password='pass123', email='u@t.com')
        self.target = User.objects.create_user(username='target', password='pass123', email='t@t.com')
        self.tokens = get_tokens(self.user)

    def test_create_complaint(self):
        response = self.client.post(reverse('complaints_list'), {
            'target_user_id': self.target.id,
            'reason': 'Spam',
            'description': 'Sending spam messages'
        }, HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_list_complaints(self):
        Complaint.objects.create(author=self.user, target_user=self.target, reason='Spam', description='x')
        response = self.client.get(reverse('complaints_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)

    def test_create_complaint_unauthorized(self):
        response = self.client.post(reverse('complaints_list'), {
            'target_user_id': self.target.id,
            'reason': 'Spam',
            'description': 'x'
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class VerificationAPITests(APITestCase):
    # Тесты верификации email/телефона: отправка кода и подтверждение
    # (проверяется, что флаг email_verified становится True)

    def setUp(self):
        self.user = User.objects.create_user(username='user', password='pass123', email='u@t.com')
        self.tokens = get_tokens(self.user)

    def test_send_verification(self):
        response = self.client.post(reverse('send_verification'), {'verification_type': 'email'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(VerificationCode.objects.filter(
            user=self.user, verification_type='email', is_used=False).count(), 1)

    def test_send_verification_invalidates_old_codes(self):
        # Новый код отменяет предыдущий — старым подтвердить уже нельзя
        old = VerificationCode.objects.create(
            user=self.user, code='111111', verification_type='email',
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        response = self.client.post(reverse('send_verification'), {'verification_type': 'email'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        old.refresh_from_db()
        self.assertTrue(old.is_used)
        self.assertEqual(VerificationCode.objects.filter(
            user=self.user, verification_type='email', is_used=False).count(), 1)

    def test_confirm_verification(self):
        code = VerificationCode.objects.create(
            user=self.user, code='123456', verification_type='email',
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        response = self.client.post(reverse('confirm_verification'),
                                    {'verification_type': 'email', 'code': '123456'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.email_verified)

    def test_confirm_wrong_code(self):
        VerificationCode.objects.create(
            user=self.user, code='123456', verification_type='email',
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        response = self.client.post(reverse('confirm_verification'),
                                    {'verification_type': 'email', 'code': '000000'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_confirm_code_attempts_limit(self):
        # После 5 неверных попыток даже правильный код перестаёт работать
        VerificationCode.objects.create(
            user=self.user, code='123456', verification_type='email',
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        for _ in range(5):
            response = self.client.post(reverse('confirm_verification'),
                                        {'verification_type': 'email', 'code': '000000'},
                                        HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response = self.client.post(reverse('confirm_verification'),
                                    {'verification_type': 'email', 'code': '123456'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertFalse(self.user.email_verified)


class PasswordResetAPITests(APITestCase):
    # Тесты сброса пароля: запрос кода на email, подтверждение кода
    # и смена пароля (проверяется, что новый пароль работает)

    def setUp(self):
        self.user = User.objects.create_user(username='user', password='pass123', email='u@t.com')
        self.user2 = User.objects.create_user(username='user2', password='pass123', email='u2@t.com')

    def test_password_reset_request(self):
        response = self.client.post(reverse('password_reset'), {'email': 'u@t.com'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(VerificationCode.objects.filter(
            user=self.user, verification_type='password_reset', is_used=False).exists())

    def test_password_reset_request_nonexistent_email(self):
        # Ответ не должен отличаться от существующего email (защита от перебора почт)
        response = self.client.post(reverse('password_reset'), {'email': 'no@t.com'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(VerificationCode.objects.count(), 0)

    def test_password_reset_request_invalidates_old_codes(self):
        old = VerificationCode.objects.create(
            user=self.user, code='111111', verification_type='password_reset',
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        response = self.client.post(reverse('password_reset'), {'email': 'u@t.com'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        old.refresh_from_db()
        self.assertTrue(old.is_used)

    def test_password_reset_confirm(self):
        VerificationCode.objects.create(
            user=self.user, code='654321', verification_type='password_reset',
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        response = self.client.post(reverse('password_reset_confirm'), {
            'email': 'u@t.com', 'code': '654321', 'new_password': 'newpass123'
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('newpass123'))

    def test_password_reset_wrong_code(self):
        VerificationCode.objects.create(
            user=self.user, code='654321', verification_type='password_reset',
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        response = self.client.post(reverse('password_reset_confirm'), {
            'email': 'u@t.com', 'code': '000000', 'new_password': 'newpass123'
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_password_reset_weak_password_rejected(self):
        VerificationCode.objects.create(
            user=self.user, code='654321', verification_type='password_reset',
            expires_at=timezone.now() + timedelta(minutes=10)
        )
        response = self.client.post(reverse('password_reset_confirm'), {
            'email': 'u@t.com', 'code': '654321', 'new_password': '12345678'
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('pass123'))

    def test_password_reset_confirm_nonexistent_email(self):
        response = self.client.post(reverse('password_reset_confirm'), {
            'email': 'no@t.com', 'code': '654321', 'new_password': 'newpass123'
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class PasswordChangeAPITests(APITestCase):
    # Тесты смены пароля авторизованного пользователя (старый + новый пароль)

    def setUp(self):
        self.user = User.objects.create_user(username='user', password='pass123', email='u@t.com')
        self.tokens = get_tokens(self.user)

    def test_change_password(self):
        response = self.client.post(reverse('password_change'),
                                    {'old_password': 'pass123', 'new_password': 'newpass123'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('newpass123'))

    def test_change_password_wrong_old(self):
        response = self.client.post(reverse('password_change'),
                                    {'old_password': 'wrong', 'new_password': 'newpass123'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('pass123'))

    def test_change_password_unauthorized(self):
        response = self.client.post(reverse('password_change'),
                                    {'old_password': 'pass123', 'new_password': 'newpass123'},
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_change_password_weak_new_password_rejected(self):
        response = self.client.post(reverse('password_change'),
                                    {'old_password': 'pass123', 'new_password': '12345678'},
                                    HTTP_AUTHORIZATION=f'Bearer {self.tokens["access"]}',
                                    format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('pass123'))


class CalendarAPITests(APITestCase):
    # Тесты календаря доступности: отдаёт статус каждого дня месяца (free/booked/blocked/past)

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )

    def test_calendar(self):
        now = timezone.now()
        response = self.client.get(f'/car/{self.car.id}/calendar/?year={now.year}&month={now.month}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('days', response.data)

    def test_calendar_not_found(self):
        response = self.client.get('/car/99999/calendar/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class AvailableCarAPITests(APITestCase):
    # Тесты поиска свободных машин по датам:
    # машина с бронью на эти даты не должна попадать в выдачу

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )

    def test_available_cars(self):
        start = date.today() + timedelta(days=30)
        end = date.today() + timedelta(days=35)
        response = self.client.get(
            f'{reverse("car_available")}?start_date={start.isoformat()}&end_date={end.isoformat()}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(self.car.id, [c['id'] for c in response.data['results']])

    def test_available_cars_booked_excluded(self):
        renter = User.objects.create_user(username='renter', password='pass123')
        start = date.today() + timedelta(days=30)
        end = date.today() + timedelta(days=35)
        Rental.objects.create(
            car=self.car, renter=renter,
            start_date=start, end_date=end,
            total_price=300, status='confirmed'
        )
        response = self.client.get(
            f'{reverse("car_available")}?start_date={start.isoformat()}&end_date={end.isoformat()}'
        )
        self.assertNotIn(self.car.id, [c['id'] for c in response.data['results']])

    def test_available_cars_with_active_rental_on_other_dates(self):
        # Машина занята на даты 30-35, но свободна на 10-15:
        # раньше is_available=False исключал её из выдачи на ЛЮБЫЕ даты
        renter = User.objects.create_user(username='renter', password='pass123')
        Rental.objects.create(
            car=self.car, renter=renter,
            start_date=date.today() + timedelta(days=30),
            end_date=date.today() + timedelta(days=35),
            total_price=300, status='confirmed'
        )
        free_start = date.today() + timedelta(days=10)
        free_end = date.today() + timedelta(days=15)
        response = self.client.get(
            f'{reverse("car_available")}?start_date={free_start.isoformat()}&end_date={free_end.isoformat()}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(self.car.id, [c['id'] for c in response.data['results']])

    def test_available_cars_blocked_dates_excluded(self):
        # Даты, которые владелец заблокировал вручную, тоже исключают машину
        start = date.today() + timedelta(days=20)
        end = date.today() + timedelta(days=25)
        CarUnavailableDate.objects.create(car=self.car, start_date=start, end_date=end, reason='Ремонт')
        response = self.client.get(
            f'{reverse("car_available")}?start_date={start.isoformat()}&end_date={end.isoformat()}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn(self.car.id, [c['id'] for c in response.data['results']])
        # На другие даты машина по-прежнему доступна
        free_start = date.today() + timedelta(days=10)
        free_end = date.today() + timedelta(days=15)
        response = self.client.get(
            f'{reverse("car_available")}?start_date={free_start.isoformat()}&end_date={free_end.isoformat()}'
        )
        self.assertIn(self.car.id, [c['id'] for c in response.data['results']])


class StatsAPITests(APITestCase):
    # Тесты статистики: глобальная доступна всем,
    # статистика владельца — только пользователям с is_owner=True

    def test_global_stats(self):
        response = self.client.get(reverse('stats'))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_cars', response.data)
        self.assertIn('total_users', response.data)

    def test_owner_stats(self):
        owner = User.objects.create_user(username='owner', password='pass123', is_owner=True)
        tokens = get_tokens(owner)
        response = self.client.get(reverse('owner_stats'),
                                   HTTP_AUTHORIZATION=f'Bearer {tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_earnings', response.data)

    def test_owner_stats_forbidden_for_renter(self):
        renter = User.objects.create_user(username='renter', password='pass123')
        tokens = get_tokens(renter)
        response = self.client.get(reverse('owner_stats'),
                                   HTTP_AUTHORIZATION=f'Bearer {tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class CarUnavailableDateAPITests(APITestCase):
    # Тесты заблокированных дат: владелец может заблокировать дни своей машины

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True)
        self.owner_tokens = get_tokens(self.owner)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )

    def test_block_dates(self):
        start = date.today() + timedelta(days=20)
        end = date.today() + timedelta(days=25)
        response = self.client.post(f'/car/{self.car.id}/unavailable/', {
            'start_date': start.isoformat(), 'end_date': end.isoformat(), 'reason': 'Maintenance'
        }, HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_list_blocked_dates(self):
        CarUnavailableDate.objects.create(car=self.car, start_date=date(2025, 1, 1), end_date=date(2025, 1, 5))
        response = self.client.get(f'/car/{self.car.id}/unavailable/',
                                   HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_block_dates_invalid_range(self):
        start = date.today() + timedelta(days=20)
        end = date.today() + timedelta(days=15)
        response = self.client.post(f'/car/{self.car.id}/unavailable/', {
            'start_date': start.isoformat(), 'end_date': end.isoformat(), 'reason': 'Bad'
        }, HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_block_dates_overlap_rejected(self):
        start = date.today() + timedelta(days=20)
        end = date.today() + timedelta(days=25)
        CarUnavailableDate.objects.create(car=self.car, start_date=start, end_date=end)
        response = self.client.post(f'/car/{self.car.id}/unavailable/', {
            'start_date': (start + timedelta(days=2)).isoformat(),
            'end_date': (end + timedelta(days=2)).isoformat(), 'reason': 'Overlap'
        }, HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(CarUnavailableDate.objects.filter(car=self.car).count(), 1)

    def test_delete_blocked_dates(self):
        start = date.today() + timedelta(days=20)
        end = date.today() + timedelta(days=25)
        blocked = CarUnavailableDate.objects.create(car=self.car, start_date=start, end_date=end)
        response = self.client.delete(f'/car/unavailable/{blocked.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(CarUnavailableDate.objects.filter(id=blocked.id).exists())

    def test_delete_blocked_dates_not_owner(self):
        other = User.objects.create_user(username='other', password='pass123', is_owner=True)
        other_tokens = get_tokens(other)
        start = date.today() + timedelta(days=20)
        end = date.today() + timedelta(days=25)
        blocked = CarUnavailableDate.objects.create(car=self.car, start_date=start, end_date=end)
        response = self.client.delete(f'/car/unavailable/{blocked.id}/',
                                      HTTP_AUTHORIZATION=f'Bearer {other_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertTrue(CarUnavailableDate.objects.filter(id=blocked.id).exists())


class AdminUserAPITests(APITestCase):
    # Тесты админ-управления пользователями (для дашборда админа во фронте):
    # список, блокировка, верификация, назначение ролей — только для staff

    def setUp(self):
        self.admin = User.objects.create_user(username='admin', password='pass123', is_staff=True)
        self.admin_tokens = get_tokens(self.admin)
        self.user = User.objects.create_user(username='user', password='pass123', email='u@t.com')

    def test_admin_list_users(self):
        response = self.client.get(reverse('admin_users_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 2)

    def test_admin_users_forbidden_for_regular_user(self):
        user_tokens = get_tokens(self.user)
        response = self.client.get(reverse('admin_users_list'),
                                   HTTP_AUTHORIZATION=f'Bearer {user_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_block_user(self):
        # Блокировка = is_active: False (пользователь не сможет зайти)
        response = self.client.patch(f'/admin/users/{self.user.id}/', {'is_active': False},
                                     HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_active)

    def test_admin_verify_user(self):
        # Подтверждение личности
        response = self.client.patch(f'/admin/users/{self.user.id}/', {'is_verified': True},
                                     HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_verified)

    def test_admin_assign_owner_role(self):
        # Назначение роли владельца
        response = self.client.patch(f'/admin/users/{self.user.id}/', {'is_owner': True},
                                     HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_owner)

    def test_admin_cannot_change_superuser(self):
        # Обычный staff не может менять суперпользователя
        superuser = User.objects.create_superuser(username='root', password='pass123')
        response = self.client.patch(f'/admin/users/{superuser.id}/', {'is_active': False},
                                     HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class AdminComplaintAPITests(APITestCase):
    # Тесты: админ может менять статус жалобы и отвечать на неё через API

    def setUp(self):
        self.admin = User.objects.create_user(username='admin', password='pass123', is_staff=True)
        self.admin_tokens = get_tokens(self.admin)
        self.user = User.objects.create_user(username='user', password='pass123', email='u@t.com')
        self.user_tokens = get_tokens(self.user)
        self.target = User.objects.create_user(username='target', password='pass123', email='t@t.com')
        self.complaint = Complaint.objects.create(
            author=self.user, target_user=self.target, reason='Spam', description='x'
        )

    def test_admin_update_complaint_status_and_response(self):
        response = self.client.patch(f'/complaints/{self.complaint.id}/', {
            'status': 'resolved', 'admin_response': 'Мы разобрались'
        }, HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.complaint.refresh_from_db()
        self.assertEqual(self.complaint.status, 'resolved')
        self.assertEqual(self.complaint.admin_response, 'Мы разобрались')

    def test_user_cannot_change_status(self):
        # У обычного пользователя поля status/admin_response — read_only
        response = self.client.patch(f'/complaints/{self.complaint.id}/', {'status': 'resolved'},
                                     HTTP_AUTHORIZATION=f'Bearer {self.user_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.complaint.refresh_from_db()
        self.assertEqual(self.complaint.status, 'pending')


class AnalyticsAPITests(APITestCase):
    # Тесты аналитики: личный кабинет (свой дашборд) и дашборд админа

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True, email='o@t.com')
        self.owner_tokens = get_tokens(self.owner)
        self.admin = User.objects.create_user(username='admin', password='pass123', is_staff=True)
        self.admin_tokens = get_tokens(self.admin)
        self.renter = User.objects.create_user(username='renter', password='pass123', email='rr@t.com')
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )
        # Аренда на 5 дней (1-5 января). Status completed — сигналы не создают чат
        self.rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date(2025, 1, 1), end_date=date(2025, 1, 5),
            total_price=250, status='completed'
        )

    def test_owner_analytics(self):
        response = self.client.get(reverse('analytics'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('rentals_by_status', response.data)
        self.assertIn('revenue_by_month', response.data)
        self.assertIn('cars_by_brand', response.data)
        # Сдаваемость: машина сдавалась 5 дней, 1 аренда.
        # Ключи соответствуют CarListSerializer (id, brand, model_name).
        self.assertIn('cars_rental_days', response.data)
        car_stats = response.data['cars_rental_days'][0]
        self.assertEqual(car_stats['rental_days'], 5)
        self.assertEqual(car_stats['rental_count'], 1)
        self.assertEqual(car_stats['id'], self.car.id)
        self.assertEqual(car_stats['brand'], 'Toyota')
        self.assertEqual(car_stats['model_name'], 'Camry')

    def test_admin_analytics(self):
        response = self.client.get(reverse('admin_analytics'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('cars_by_brand', response.data)
        self.assertIn('rental_statuses', response.data)
        # Активность без денег: есть число аренд по месяцам, НЕТ доходов
        self.assertIn('rentals_by_month', response.data)
        self.assertNotIn('revenue_total', response.data)
        self.assertNotIn('revenue_by_month', response.data)
        # Топ машин по дням на всей платформе
        self.assertIn('top_cars_by_days', response.data)
        top_car = response.data['top_cars_by_days'][0]
        self.assertEqual(top_car['rental_days'], 5)
        self.assertEqual(top_car['rental_count'], 1)
        self.assertEqual(top_car['brand'], 'Toyota')
        self.assertEqual(top_car['model_name'], 'Camry')
        self.assertEqual(response.data['rental_days_total'], 5)

    def test_admin_analytics_forbidden_for_regular_user(self):
        response = self.client.get(reverse('admin_analytics'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.owner_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class OperationsAPITests(APITestCase):
    # Тесты журнала операций: у пользователя — свои, у админа — все

    def setUp(self):
        self.owner = User.objects.create_user(username='owner', password='pass123', is_owner=True, email='o@t.com')
        self.renter = User.objects.create_user(username='renter', password='pass123', email='r@t.com')
        self.admin = User.objects.create_user(username='admin', password='pass123', is_staff=True)
        self.renter_tokens = get_tokens(self.renter)
        self.admin_tokens = get_tokens(self.admin)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )
        # Статус completed — чтобы сигналы не создавали чат и не слали уведомления
        self.rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date(2025, 1, 1), end_date=date(2025, 1, 5),
            total_price=250, status='completed'
        )

    def test_user_operations(self):
        response = self.client.get(reverse('operations'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['type'], 'rental')
        self.assertEqual(response.data['results'][0]['status'], 'completed')

    def test_admin_operations(self):
        response = self.client.get(reverse('admin_operations'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['username'], 'renter')
        self.assertEqual(response.data['results'][0]['description'], 'Toyota Camry')
        # Админ не должен видеть суммы операций (финансы пользователей анонимны)
        self.assertNotIn('amount', response.data['results'][0])

    def test_operations_pagination(self):
        # Больше записей, чем page_size (20) — отдаётся пагинированный ответ
        for _ in range(5):
            Rental.objects.create(
                car=self.car, renter=self.renter,
                start_date=date(2026, 1, 1), end_date=date(2026, 1, 3),
                total_price=100, status='completed'
            )
        response = self.client.get(reverse('operations'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 6)  # 5 новых + 1 из setUp
        self.assertIn('next', response.data)
        self.assertIn('previous', response.data)
        self.assertIsInstance(response.data['results'], list)

    def test_operations_unauthorized(self):
        response = self.client.get(reverse('operations'))
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_operations_mixed_types_sorted_newest_first(self):
        Feedback.objects.create(
            rental=self.rental, feedback_type='car', author=self.renter,
            rating=5, comment='Отличная машина'
        )
        Complaint.objects.create(
            author=self.renter, target_user=self.owner, rental=self.rental,
            reason='Проблема', description='Подробности'
        )
        response = self.client.get(reverse('operations'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.renter_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 3)
        results = response.data['results']
        dates = [item['date'] for item in results]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertEqual({item['type'] for item in results}, {'rental', 'feedback', 'complaint'})
        feedback = next(item for item in results if item['type'] == 'feedback')
        self.assertEqual(feedback['rating'], 5)
        rental = next(item for item in results if item['type'] == 'rental')
        self.assertEqual(rental['amount'], '250.00')

    def test_admin_operations_include_username_for_all_types(self):
        Feedback.objects.create(
            rental=self.rental, feedback_type='car', author=self.renter,
            rating=4, comment='Норм'
        )
        Complaint.objects.create(
            author=self.renter, target_user=self.owner, rental=self.rental,
            reason='Проблема', description='Подробности'
        )
        response = self.client.get(reverse('admin_operations'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 3)
        for item in response.data['results']:
            self.assertEqual(item['username'], 'renter')
            self.assertNotIn('amount', item)
            self.assertNotIn('rating', item)


class AuditLogAPITests(APITestCase):
    # Тесты журнала аудита: запись при важных действиях и просмотр только админом

    def setUp(self):
        self.admin = User.objects.create_user(username='admin', password='pass123', is_staff=True)
        self.admin_tokens = get_tokens(self.admin)
        self.target = User.objects.create_user(username='target', password='pass123', email='t@t.com')

    def test_admin_list_audit(self):
        response = self.client.get(reverse('admin_audit'),
                                   HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('results', response.data)

    def test_audit_forbidden_for_regular_user(self):
        user = User.objects.create_user(username='user', password='pass123')
        tokens = get_tokens(user)
        response = self.client.get(reverse('admin_audit'),
                                   HTTP_AUTHORIZATION=f'Bearer {tokens["access"]}')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_register_creates_audit(self):
        response = self.client.post(reverse('register'), {
            'username': 'newuser', 'email': 'n@t.com', 'password': 'StrongPass123!'
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(AuditLog.objects.filter(action='user.registered').exists())

    def test_block_user_creates_audit(self):
        response = self.client.patch(f'/admin/users/{self.target.id}/', {'is_active': False},
                                     HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(AuditLog.objects.filter(action='user.blocked', user=self.admin).exists())

    def test_complaint_status_creates_audit(self):
        complaint = Complaint.objects.create(
            author=self.target, target_user=self.admin, reason='Spam', description='x'
        )
        response = self.client.patch(f'/complaints/{complaint.id}/', {'status': 'resolved'},
                                     HTTP_AUTHORIZATION=f'Bearer {self.admin_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(AuditLog.objects.filter(action='complaint.status_changed').exists())

    def test_regular_edit_does_not_create_audit(self):
        # Обычное редактирование профиля пользователем НЕ пишется в аудит
        user_tokens = get_tokens(self.target)
        response = self.client.patch(f'/users/{self.target.id}/', {'first_name': 'John'},
                                     HTTP_AUTHORIZATION=f'Bearer {user_tokens["access"]}', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(AuditLog.objects.count(), 0)


@override_settings(CELERY_BROKER_URL='')
class NotificationBackgroundTests(TestCase):
    # Тесты фоновых уведомлений: письма и SMS отправляются только после
    # коммита транзакции и в отдельном потоке, чтобы не тормозить запросы.

    @mock.patch('project.services.run_in_background')
    def test_send_email_in_background_after_commit(self, mock_bg):
        with self.captureOnCommitCallbacks(execute=True):
            send_email_in_background('Тема', 'Текст', ['user@t.com'])
        mock_bg.assert_called_once_with(send_email, 'Тема', 'Текст', ['user@t.com'])

    @mock.patch('project.services.run_in_background')
    def test_send_sms_in_background_after_commit(self, mock_bg):
        with self.captureOnCommitCallbacks(execute=True):
            send_sms_in_background('+996700000000', 'Привет')
        mock_bg.assert_called_once_with(send_sms, '+996700000000', 'Привет')

    @mock.patch('project.services.run_in_background')
    def test_rental_creation_schedules_notifications_after_commit(self, mock_bg):
        owner = User.objects.create_user(username='owner', password='pass123', is_owner=True,
                                         email='o@t.com', phone_number='+996700000001')
        renter = User.objects.create_user(username='renter', password='pass123',
                                          email='r@t.com', phone_number='+996700000002')
        car = Car.objects.create(
            owner=owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=50, description='', location='Moscow'
        )
        with self.captureOnCommitCallbacks(execute=True):
            Rental.objects.create(
                car=car, renter=renter,
                start_date=date.today() + timedelta(days=30),
                end_date=date.today() + timedelta(days=35),
                total_price=300, status='pending'
            )
        # Письмо владельцу + SMS владельцу
        self.assertEqual(mock_bg.call_count, 2)
        sent_funcs = [call.args[0] for call in mock_bg.call_args_list]
        self.assertIn(send_email, sent_funcs)
        self.assertIn(send_sms, sent_funcs)

    @override_settings(CELERY_BROKER_URL='redis://localhost:6379/0')
    @mock.patch('project.tasks.send_email_task.delay')
    @mock.patch('project.services.run_in_background')
    def test_email_uses_celery_when_configured(self, mock_bg, mock_delay):
        with self.captureOnCommitCallbacks(execute=True):
            send_email_in_background('Тема', 'Текст', ['user@t.com'])
        mock_delay.assert_called_once_with('Тема', 'Текст', ['user@t.com'])
        mock_bg.assert_not_called()

    @override_settings(CELERY_BROKER_URL='redis://localhost:6379/0')
    @mock.patch('project.tasks.send_sms_task.delay')
    @mock.patch('project.services.run_in_background')
    def test_sms_uses_celery_when_configured(self, mock_bg, mock_delay):
        with self.captureOnCommitCallbacks(execute=True):
            send_sms_in_background('+996700000000', 'Привет')
        mock_delay.assert_called_once_with('+996700000000', 'Привет')
        mock_bg.assert_not_called()

    @override_settings(CELERY_BROKER_URL='redis://localhost:6379/0')
    @mock.patch('project.tasks.send_email_task.delay', side_effect=ConnectionError('redis down'))
    @mock.patch('project.services.run_in_background')
    def test_email_falls_back_to_thread_when_celery_fails(self, mock_bg, mock_delay):
        with self.assertLogs('project.services', level='WARNING'):
            with self.captureOnCommitCallbacks(execute=True):
                send_email_in_background('Тема', 'Текст', ['user@t.com'])
        mock_delay.assert_called_once_with('Тема', 'Текст', ['user@t.com'])
        mock_bg.assert_called_once_with(send_email, 'Тема', 'Текст', ['user@t.com'])


class _FakeUrlResponse:
    # Минимальная замена ответу urlopen для тестов HTTP-клиента ЮKassa
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@override_settings(
    YOOKASSA_SHOP_ID='123456',
    YOOKASSA_SECRET_KEY='test_secret',
    YOOKASSA_RETURN_URL='https://example.com/rentals',
    YOOKASSA_API_URL='https://api.yookassa.ru/v3',
    YOOKASSA_TIMEOUT=15,
)
class PaymentServiceTests(TestCase):
    # Тесты сервиса ЮKassa без реальных HTTP-запросов: сборка запроса,
    # проверка ответа, защита от подмены суммы/валюты/ID платежа.

    def setUp(self):
        # Пароль не нужен — эти тесты не логинятся, поэтому без хеширования
        self.owner = User.objects.create(username='pay_owner_service')
        self.renter = User.objects.create(username='pay_renter_service')
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=100, description='', location='Moscow',
        )
        self.rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date(2026, 6, 1), end_date=date(2026, 6, 3),
            total_price=Decimal('300.00'), status='confirmed',
        )
        self.payment = Payment.objects.create(
            rental=self.rental, amount=Decimal('300.00'), currency='RUB',
        )

    def _remote(self, **overrides):
        data = {
            'id': 'yk-payment-1',
            'status': 'pending',
            'amount': {'value': '300.00', 'currency': 'RUB'},
            'confirmation': {
                'type': 'redirect',
                'confirmation_url': 'https://yookassa.ru/checkout/pay-1',
            },
        }
        data.update(overrides)
        return data

    def test_payments_enabled_requires_both_keys(self):
        self.assertTrue(payment_service.payments_enabled())
        with override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='secret'):
            self.assertFalse(payment_service.payments_enabled())
        with override_settings(YOOKASSA_SHOP_ID='123', YOOKASSA_SECRET_KEY=''):
            self.assertFalse(payment_service.payments_enabled())
        with override_settings(YOOKASSA_SHOP_ID='  ', YOOKASSA_SECRET_KEY='  '):
            self.assertFalse(payment_service.payments_enabled())

    def test_auth_header_is_basic_base64(self):
        expected = 'Basic ' + base64.b64encode(b'123456:test_secret').decode('ascii')
        self.assertEqual(payment_service._auth_header(), expected)

    @mock.patch('project.payments._request_yookassa')
    def test_create_payment_sends_expected_payload(self, mock_request):
        mock_request.return_value = self._remote()
        payment_service.create_yookassa_payment(self.payment)

        args, kwargs = mock_request.call_args
        self.assertEqual(args, ('POST', 'payments'))
        self.assertEqual(kwargs['idempotence_key'], self.payment.idempotence_key)
        payload = kwargs['payload']
        self.assertEqual(payload['amount'], {'value': '300.00', 'currency': 'RUB'})
        self.assertTrue(payload['capture'])
        self.assertEqual(payload['confirmation']['type'], 'redirect')
        self.assertEqual(
            payload['confirmation']['return_url'],
            f'https://example.com/rentals?payment=return&rental_id={self.rental.id}',
        )
        self.assertEqual(payload['metadata']['rental_id'], str(self.rental.id))
        self.assertEqual(payload['metadata']['payment_id'], str(self.payment.id))
        self.assertIn('Toyota Camry', payload['description'])

    @mock.patch('project.payments.urlrequest.urlopen')
    def test_request_uses_auth_idempotence_and_parses_json(self, mock_urlopen):
        mock_urlopen.return_value = _FakeUrlResponse(b'{"ok": true}')
        result = payment_service._request_yookassa(
            'POST', 'payments', payload={'x': 1}, idempotence_key='key-1'
        )
        self.assertEqual(result, {'ok': True})

        req = mock_urlopen.call_args.args[0]
        self.assertEqual(mock_urlopen.call_args.kwargs['timeout'], 15)
        self.assertEqual(req.full_url, 'https://api.yookassa.ru/v3/payments')
        self.assertEqual(req.get_method(), 'POST')
        headers = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(headers['authorization'], payment_service._auth_header())
        self.assertEqual(headers['content-type'], 'application/json')
        self.assertEqual(headers['idempotence-key'], 'key-1')
        self.assertEqual(json.loads(req.data.decode('utf-8')), {'x': 1})
        self.assertNotIn('test_secret', repr(headers))

    @mock.patch('project.payments.urlrequest.urlopen')
    def test_request_http_error_contains_description_and_hides_secret(self, mock_urlopen):
        error_body = io.BytesIO(json.dumps({'description': 'Неверный секретный ключ'}).encode('utf-8'))
        mock_urlopen.side_effect = urlerror.HTTPError(
            'https://api.yookassa.ru/v3/payments', 401, 'Unauthorized', None, error_body
        )
        with self.assertRaises(payment_service.YooKassaError) as ctx:
            payment_service._request_yookassa('POST', 'payments', payload={})
        message = str(ctx.exception)
        self.assertIn('401', message)
        self.assertIn('Неверный секретный ключ', message)
        self.assertNotIn('test_secret', message)

    @mock.patch('project.payments.urlrequest.urlopen')
    def test_request_network_error(self, mock_urlopen):
        mock_urlopen.side_effect = urlerror.URLError('network down')
        with self.assertRaises(payment_service.YooKassaError) as ctx:
            payment_service.fetch_yookassa_payment('yk-1')
        self.assertIn('связаться', str(ctx.exception))
        self.assertNotIn('test_secret', str(ctx.exception))

    @mock.patch('project.payments.urlrequest.urlopen')
    def test_request_invalid_json(self, mock_urlopen):
        mock_urlopen.return_value = _FakeUrlResponse(b'not-json')
        with self.assertRaises(payment_service.YooKassaError) as ctx:
            payment_service.fetch_yookassa_payment('yk-1')
        self.assertIn('некорректный ответ', str(ctx.exception))

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    @mock.patch('project.payments.urlrequest.urlopen')
    def test_request_disabled_raises_before_network(self, mock_urlopen):
        with self.assertRaises(payment_service.YooKassaError):
            payment_service._request_yookassa('GET', 'payments/1')
        mock_urlopen.assert_not_called()

    @mock.patch('project.payments._request_yookassa')
    def test_fetch_quotes_payment_id(self, mock_request):
        mock_request.return_value = self._remote()
        payment_service.fetch_yookassa_payment('id/with space')
        mock_request.assert_called_once_with('GET', 'payments/id%2Fwith%20space')

    def test_apply_remote_data_rejects_invalid_payloads(self):
        cases = [
            ('bad_status', self._remote(status='unknown'), 'статус'),
            ('bad_amount', self._remote(amount={'value': '999.00', 'currency': 'RUB'}), 'Сумма'),
            ('bad_currency', self._remote(amount={'value': '300.00', 'currency': 'USD'}), 'Валюта'),
            ('no_id', {k: v for k, v in self._remote().items() if k != 'id'}, 'id'),
            ('no_amount', {k: v for k, v in self._remote().items() if k != 'amount'}, 'суммы'),
        ]
        for name, payload, expected in cases:
            with self.subTest(name=name):
                payment = Payment.objects.create(
                    rental=self.rental, amount=Decimal('300.00'), currency='RUB'
                )
                with self.assertRaises(payment_service.PaymentPayloadError) as ctx:
                    payment_service.apply_remote_payment_data(payment, payload)
                self.assertIn(expected, str(ctx.exception))
                payment.refresh_from_db()
                self.assertEqual(payment.status, 'pending')
                self.assertFalse(payment.yookassa_payment_id)

    def test_apply_remote_data_rejects_other_payment_id(self):
        self.payment.yookassa_payment_id = 'yk-old'
        self.payment.save(update_fields=['yookassa_payment_id'])
        with self.assertRaises(payment_service.PaymentPayloadError):
            payment_service.apply_remote_payment_data(self.payment, self._remote(id='yk-new'))

    def test_apply_remote_succeeded_is_final(self):
        changed = payment_service.apply_remote_payment_data(
            self.payment, self._remote(status='succeeded')
        )
        self.assertTrue(changed)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'succeeded')
        self.assertEqual(self.payment.yookassa_payment_id, 'yk-payment-1')
        self.assertIsNotNone(self.payment.paid_at)
        paid_at = self.payment.paid_at
        self.assertEqual(AuditLog.objects.filter(action='payment.succeeded').count(), 1)

        # Запоздавшее событие canceled не откатывает успешный платёж
        changed = payment_service.apply_remote_payment_data(
            self.payment, self._remote(status='canceled')
        )
        self.assertFalse(changed)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'succeeded')
        self.assertEqual(self.payment.paid_at, paid_at)
        self.assertEqual(AuditLog.objects.filter(action='payment.succeeded').count(), 1)

    def test_apply_remote_canceled_saves_reason(self):
        payload = self._remote(
            status='canceled',
            cancellation_details={'party': 'yoo_money', 'reason': 'canceled_by_user'},
        )
        self.assertTrue(payment_service.apply_remote_payment_data(self.payment, payload))
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'canceled')
        self.assertEqual(self.payment.error_message, 'canceled_by_user')
        self.assertTrue(AuditLog.objects.filter(action='payment.canceled').exists())

    def test_apply_remote_pending_saves_confirmation_url(self):
        self.assertTrue(payment_service.apply_remote_payment_data(self.payment, self._remote()))
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'pending')
        self.assertEqual(self.payment.yookassa_payment_id, 'yk-payment-1')
        self.assertEqual(
            self.payment.confirmation_url, 'https://yookassa.ru/checkout/pay-1'
        )
        # Статус не изменился — запись в аудит не создаётся
        self.assertEqual(AuditLog.objects.count(), 0)


@override_settings(
    YOOKASSA_SHOP_ID='123456',
    YOOKASSA_SECRET_KEY='test_secret',
    YOOKASSA_RETURN_URL='https://example.com/rentals',
    YOOKASSA_API_URL='https://api.yookassa.ru/v3',
    YOOKASSA_TIMEOUT=15,
)
class RefundServiceTests(TestCase):
    # Тесты сервиса возвратов ЮKassa без реальных HTTP-запросов:
    # создание возврата, отмена незавершённого платежа, проверка ответа
    # и защита от двойного возврата/подмены суммы/платежа.

    def setUp(self):
        self.owner = User.objects.create(username='refund_owner_service')
        self.renter = User.objects.create(username='refund_renter_service')
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=100, description='', location='Moscow',
        )
        self.rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=date(2026, 6, 1), end_date=date(2026, 6, 3),
            total_price=Decimal('300.00'), status='confirmed',
        )
        self.payment = Payment.objects.create(
            rental=self.rental,
            amount=Decimal('300.00'),
            currency='RUB',
            status='succeeded',
            yookassa_payment_id='yk-payment-1',
            paid_at=timezone.now(),
        )

    def _remote_payment(self, **overrides):
        data = {
            'id': 'yk-payment-1',
            'status': 'pending',
            'amount': {'value': '300.00', 'currency': 'RUB'},
        }
        data.update(overrides)
        return data

    def _remote_refund(self, **overrides):
        data = {
            'id': 'yk-refund-1',
            'status': 'pending',
            'amount': {'value': '300.00', 'currency': 'RUB'},
            'payment_id': 'yk-payment-1',
        }
        data.update(overrides)
        return data

    def _make_refund(self, **kwargs):
        defaults = {
            'payment': self.payment,
            'amount': Decimal('300.00'),
            'currency': 'RUB',
            'status': 'pending',
        }
        defaults.update(kwargs)
        return Refund.objects.create(**defaults)

    @mock.patch('project.payments._request_yookassa')
    def test_create_refund_sends_expected_payload(self, mock_request):
        refund = self._make_refund()
        mock_request.return_value = self._remote_refund()
        payment_service.create_yookassa_refund(refund)

        args, kwargs = mock_request.call_args
        self.assertEqual(args, ('POST', 'refunds'))
        self.assertEqual(kwargs['idempotence_key'], refund.idempotence_key)
        payload = kwargs['payload']
        self.assertEqual(payload['payment_id'], 'yk-payment-1')
        self.assertEqual(payload['amount'], {'value': '300.00', 'currency': 'RUB'})
        self.assertIn('Toyota Camry', payload['description'])

    def test_create_refund_requires_payment_id(self):
        self.payment.yookassa_payment_id = None
        self.payment.save(update_fields=['yookassa_payment_id'])
        refund = self._make_refund()
        with self.assertRaises(payment_service.PaymentPayloadError):
            payment_service.create_yookassa_refund(refund)

    @mock.patch('project.payments._request_yookassa')
    def test_fetch_refund_quotes_id(self, mock_request):
        mock_request.return_value = self._remote_refund()
        payment_service.fetch_yookassa_refund('id/with space')
        mock_request.assert_called_once_with('GET', 'refunds/id%2Fwith%20space')

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_payment_posts_cancel_with_new_idempotence_key(self, mock_request):
        mock_request.return_value = self._remote_payment(status='canceled')
        payment_service.cancel_yookassa_payment('id/with space')
        payment_service.cancel_yookassa_payment('id/with space')

        first_args, first_kwargs = mock_request.call_args_list[0]
        second_kwargs = mock_request.call_args_list[1].kwargs
        self.assertEqual(first_args, ('POST', 'payments/id%2Fwith%20space/cancel'))
        self.assertTrue(first_kwargs['idempotence_key'])
        self.assertNotEqual(first_kwargs['idempotence_key'], self.payment.idempotence_key)
        self.assertNotEqual(first_kwargs['idempotence_key'], second_kwargs['idempotence_key'])

    def test_apply_remote_refund_rejects_invalid_payloads(self):
        cases = [
            ('bad_status', self._remote_refund(status='unknown'), 'статус'),
            ('bad_amount', self._remote_refund(amount={'value': '999.00', 'currency': 'RUB'}), 'Сумма возврата'),
            ('bad_currency', self._remote_refund(amount={'value': '300.00', 'currency': 'USD'}), 'Валюта возврата'),
            ('no_id', {k: v for k, v in self._remote_refund().items() if k != 'id'}, 'id'),
            ('no_amount', {k: v for k, v in self._remote_refund().items() if k != 'amount'}, 'суммы возврата'),
            ('no_payment_id', {k: v for k, v in self._remote_refund().items() if k != 'payment_id'}, 'ID платежа'),
            ('other_payment_id', self._remote_refund(payment_id='yk-other'), 'ID платежа'),
        ]
        for name, payload, expected in cases:
            with self.subTest(name=name):
                refund = self._make_refund()
                with self.assertRaises(payment_service.PaymentPayloadError) as ctx:
                    payment_service.apply_remote_refund_data(refund, payload)
                self.assertIn(expected, str(ctx.exception))
                refund.refresh_from_db()
                self.assertEqual(refund.status, 'pending')
                self.assertFalse(refund.yookassa_refund_id)

    def test_apply_remote_refund_rejects_other_refund_id(self):
        refund = self._make_refund(yookassa_refund_id='yk-old')
        with self.assertRaises(payment_service.PaymentPayloadError):
            payment_service.apply_remote_refund_data(refund, self._remote_refund(id='yk-new'))
        refund.refresh_from_db()
        self.assertEqual(refund.yookassa_refund_id, 'yk-old')

    def test_apply_remote_refund_succeeded_is_final(self):
        refund = self._make_refund()
        changed = payment_service.apply_remote_refund_data(
            refund, self._remote_refund(status='succeeded')
        )
        self.assertTrue(changed)
        refund.refresh_from_db()
        self.assertEqual(refund.status, 'succeeded')
        self.assertEqual(refund.yookassa_refund_id, 'yk-refund-1')
        self.assertIsNotNone(refund.refunded_at)
        refunded_at = refund.refunded_at
        self.assertEqual(AuditLog.objects.filter(action='refund.succeeded').count(), 1)

        changed = payment_service.apply_remote_refund_data(
            refund, self._remote_refund(status='canceled')
        )
        self.assertFalse(changed)
        refund.refresh_from_db()
        self.assertEqual(refund.status, 'succeeded')
        self.assertEqual(refund.refunded_at, refunded_at)
        self.assertEqual(AuditLog.objects.filter(action='refund.succeeded').count(), 1)

    def test_apply_remote_refund_pending_clears_error(self):
        refund = self._make_refund(status='failed', error_message='Нет связи')
        changed = payment_service.apply_remote_refund_data(refund, self._remote_refund())
        self.assertTrue(changed)
        refund.refresh_from_db()
        self.assertEqual(refund.status, 'pending')
        self.assertEqual(refund.error_message, '')
        self.assertEqual(refund.yookassa_refund_id, 'yk-refund-1')
        self.assertTrue(AuditLog.objects.filter(action='refund.pending').exists())

    def test_apply_remote_refund_canceled_saves_reason(self):
        refund = self._make_refund()
        payload = self._remote_refund(
            status='canceled',
            cancellation_details={'party': 'yookassa', 'reason': 'refund_canceled'},
        )
        self.assertTrue(payment_service.apply_remote_refund_data(refund, payload))
        refund.refresh_from_db()
        self.assertEqual(refund.status, 'canceled')
        self.assertEqual(refund.error_message, 'refund_canceled')
        self.assertIsNone(refund.refunded_at)
        self.assertTrue(AuditLog.objects.filter(action='refund.canceled').exists())

    @mock.patch('project.payments.create_yookassa_refund')
    def test_request_rental_refund_creates_and_applies(self, mock_create):
        mock_create.return_value = self._remote_refund(status='pending')
        refund = payment_service.request_rental_refund(self.rental)

        self.assertEqual(refund.payment_id, self.payment.id)
        self.assertEqual(refund.amount, Decimal('300.00'))
        self.assertEqual(refund.currency, 'RUB')
        self.assertEqual(refund.status, 'pending')
        self.assertEqual(refund.yookassa_refund_id, 'yk-refund-1')
        mock_create.assert_called_once_with(refund)
        self.assertEqual(Refund.objects.count(), 1)
        self.assertTrue(AuditLog.objects.filter(action='refund.created').exists())

    @mock.patch('project.payments.create_yookassa_refund')
    def test_request_rental_refund_reuses_active_refund(self, mock_create):
        refund = self._make_refund(yookassa_refund_id='yk-refund-1')
        result = payment_service.request_rental_refund(self.rental)
        self.assertEqual(result.pk, refund.pk)
        mock_create.assert_not_called()
        self.assertEqual(Refund.objects.count(), 1)

    @mock.patch('project.payments.create_yookassa_refund')
    def test_request_rental_refund_reuses_failed_same_key(self, mock_create):
        refund = self._make_refund(status='failed', error_message='Таймаут')
        key = refund.idempotence_key
        mock_create.return_value = self._remote_refund(status='succeeded')
        result = payment_service.request_rental_refund(self.rental)

        self.assertEqual(result.pk, refund.pk)
        self.assertEqual(result.status, 'succeeded')
        self.assertEqual(result.error_message, '')
        self.assertEqual(result.idempotence_key, key)
        mock_create.assert_called_once_with(refund)
        self.assertEqual(Refund.objects.count(), 1)

    @mock.patch('project.payments.create_yookassa_refund')
    def test_request_rental_refund_after_canceled_creates_new(self, mock_create):
        old = self._make_refund(status='canceled', yookassa_refund_id='yk-refund-old')
        old_key = old.idempotence_key
        mock_create.return_value = self._remote_refund(id='yk-refund-2')
        result = payment_service.request_rental_refund(self.rental)

        self.assertNotEqual(result.pk, old.pk)
        self.assertNotEqual(result.idempotence_key, old_key)
        self.assertEqual(result.status, 'pending')
        self.assertEqual(result.yookassa_refund_id, 'yk-refund-2')
        self.assertEqual(Refund.objects.count(), 2)
        old.refresh_from_db()
        self.assertEqual(old.status, 'canceled')

    @mock.patch('project.payments.create_yookassa_refund')
    def test_request_rental_refund_error_marks_failed_and_retries_same_key(self, mock_create):
        mock_create.side_effect = payment_service.YooKassaError('Нет связи с ЮKassa')
        with self.assertRaises(payment_service.YooKassaError):
            payment_service.request_rental_refund(self.rental)
        failed = Refund.objects.get()
        self.assertEqual(failed.status, 'failed')
        self.assertIn('Нет связи', failed.error_message)
        self.assertTrue(AuditLog.objects.filter(action='refund.failed').exists())
        key = failed.idempotence_key

        mock_create.side_effect = None
        mock_create.return_value = self._remote_refund(status='pending')
        refund = payment_service.request_rental_refund(self.rental)
        self.assertEqual(refund.pk, failed.pk)
        self.assertEqual(refund.idempotence_key, key)
        self.assertEqual(refund.status, 'pending')
        self.assertEqual(Refund.objects.count(), 1)
        self.assertEqual(mock_create.call_count, 2)

    def test_request_rental_refund_requires_successful_payment(self):
        self.payment.status = 'canceled'
        self.payment.save(update_fields=['status'])
        with self.assertRaises(payment_service.PaymentPayloadError) as ctx:
            payment_service.request_rental_refund(self.rental)
        self.assertIn('успешного платежа', str(ctx.exception))
        self.assertEqual(Refund.objects.count(), 0)

    @mock.patch('project.payments.cancel_yookassa_payment')
    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_sync_or_cancel_payment_syncs_to_succeeded(self, mock_fetch, mock_cancel):
        self.payment.status = 'pending'
        self.payment.save(update_fields=['status'])
        mock_fetch.return_value = self._remote_payment(status='succeeded')
        result = payment_service.sync_or_cancel_payment_for_rental(self.rental)

        self.assertEqual(result.pk, self.payment.pk)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'succeeded')
        mock_fetch.assert_called_once_with('yk-payment-1')
        mock_cancel.assert_not_called()

    @mock.patch('project.payments.cancel_yookassa_payment')
    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_sync_or_cancel_payment_cancels_remote_pending(self, mock_fetch, mock_cancel):
        self.payment.status = 'pending'
        self.payment.save(update_fields=['status'])
        mock_fetch.return_value = self._remote_payment(status='pending')
        mock_cancel.return_value = self._remote_payment(
            status='canceled', cancellation_details={'reason': 'canceled_by_user'}
        )
        result = payment_service.sync_or_cancel_payment_for_rental(self.rental)

        self.assertIsNone(result)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'canceled')
        mock_cancel.assert_called_once_with('yk-payment-1')
        self.assertTrue(AuditLog.objects.filter(action='payment.canceled').exists())

    @mock.patch('project.payments.cancel_yookassa_payment')
    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_sync_or_cancel_payment_local_pending_without_id(self, mock_fetch, mock_cancel):
        self.payment.status = 'pending'
        self.payment.yookassa_payment_id = None
        self.payment.save(update_fields=['status', 'yookassa_payment_id'])
        result = payment_service.sync_or_cancel_payment_for_rental(self.rental)

        self.assertIsNone(result)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'canceled')
        self.assertIn('Отменено', self.payment.error_message)
        mock_fetch.assert_not_called()
        mock_cancel.assert_not_called()

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_sync_or_cancel_payment_disabled_raises(self, mock_fetch):
        self.payment.status = 'pending'
        self.payment.save(update_fields=['status'])
        with self.assertRaises(payment_service.PaymentsNotConfiguredError):
            payment_service.sync_or_cancel_payment_for_rental(self.rental)
        mock_fetch.assert_not_called()

    @mock.patch('project.payments.fetch_yookassa_refund')
    def test_sync_refund_from_yookassa_applies_remote(self, mock_fetch):
        refund = self._make_refund(yookassa_refund_id='yk-refund-1')
        mock_fetch.return_value = self._remote_refund(status='succeeded')
        changed = payment_service.sync_refund_from_yookassa(refund)
        self.assertTrue(changed)
        refund.refresh_from_db()
        self.assertEqual(refund.status, 'succeeded')
        self.assertIsNotNone(refund.refunded_at)
        mock_fetch.assert_called_once_with('yk-refund-1')


@override_settings(
    YOOKASSA_SHOP_ID='123456',
    YOOKASSA_SECRET_KEY='test_secret',
    YOOKASSA_RETURN_URL='https://example.com/rentals',
    YOOKASSA_API_URL='https://api.yookassa.ru/v3',
    YOOKASSA_TIMEOUT=15,
    CELERY_BROKER_URL='',
)
class PaymentAPITests(APITestCase):
    # Тесты API оплаты: создание платежа, повторное использование pending,
    # ручная синхронизация, webhook, запрет старта без оплаты и смены дат.

    def setUp(self):
        self.owner = User.objects.create_user(username='pay_owner', password='pass123', is_owner=True)
        self.renter = User.objects.create_user(username='pay_renter', password='pass123')
        self.owner_tokens = get_tokens(self.owner)
        self.renter_tokens = get_tokens(self.renter)
        self.car = Car.objects.create(
            owner=self.owner, brand='Toyota', model_name='Camry', year=2020,
            fuel_type='petrol', transmission='auto', mileage=50000,
            price_per_day=100, description='', location='Moscow',
        )
        self.start_date = date.today() + timedelta(days=30)
        self.end_date = self.start_date + timedelta(days=2)
        self.rental = Rental.objects.create(
            car=self.car, renter=self.renter,
            start_date=self.start_date, end_date=self.end_date,
            total_price=Decimal('300.00'), status='confirmed',
        )

    def _renter_auth(self):
        return {'HTTP_AUTHORIZATION': f'Bearer {self.renter_tokens["access"]}'}

    def _owner_auth(self):
        return {'HTTP_AUTHORIZATION': f'Bearer {self.owner_tokens["access"]}'}

    def _remote(self, **overrides):
        data = {
            'id': 'yk-payment-1',
            'status': 'pending',
            'amount': {'value': '300.00', 'currency': 'RUB'},
            'confirmation': {
                'type': 'redirect',
                'confirmation_url': 'https://yookassa.ru/checkout/pay-1',
            },
        }
        data.update(overrides)
        return data

    def _make_payment(self, **kwargs):
        defaults = {
            'rental': self.rental,
            'amount': Decimal('300.00'),
            'currency': 'RUB',
            'status': 'pending',
            'yookassa_payment_id': 'yk-payment-1',
            'confirmation_url': 'https://yookassa.ru/checkout/pay-1',
        }
        defaults.update(kwargs)
        return Payment.objects.create(**defaults)

    def _remote_refund(self, **overrides):
        data = {
            'id': 'yk-refund-1',
            'status': 'pending',
            'amount': {'value': '300.00', 'currency': 'RUB'},
            'payment_id': 'yk-payment-1',
        }
        data.update(overrides)
        return data

    def _make_refund(self, payment, **kwargs):
        defaults = {
            'payment': payment,
            'amount': Decimal('300.00'),
            'currency': 'RUB',
            'status': 'pending',
            'yookassa_refund_id': 'yk-refund-1',
        }
        defaults.update(kwargs)
        return Refund.objects.create(**defaults)

    def test_rental_detail_exposes_payment_fields(self):
        response = self.client.get(f'/rental/{self.rental.id}/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['payment_status'], None)
        self.assertFalse(response.data['is_paid'])
        self.assertTrue(response.data['payments_enabled'])

        self._make_payment(status='succeeded')
        response = self.client.get(f'/rental/{self.rental.id}/', **self._renter_auth())
        self.assertEqual(response.data['payment_status'], 'succeeded')
        self.assertTrue(response.data['is_paid'])

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    def test_pay_unavailable_when_not_configured(self):
        response = self.client.get(f'/rental/{self.rental.id}/', **self._renter_auth())
        self.assertFalse(response.data['payments_enabled'])

        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(Payment.objects.count(), 0)

    @mock.patch('project.payments._request_yookassa')
    def test_pay_creates_payment(self, mock_request):
        mock_request.return_value = self._remote()
        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['status'], 'pending')
        self.assertEqual(response.data['confirmation_url'], 'https://yookassa.ru/checkout/pay-1')
        self.assertEqual(response.data['amount'], '300.00')

        payment = Payment.objects.get(rental=self.rental)
        self.assertEqual(payment.yookassa_payment_id, 'yk-payment-1')
        self.assertEqual(payment.amount, Decimal('300.00'))
        self.assertEqual(payment.currency, 'RUB')
        self.assertTrue(
            AuditLog.objects.filter(action='payment.created', object_id=payment.id).exists()
        )
        args, kwargs = mock_request.call_args
        self.assertEqual(args, ('POST', 'payments'))
        self.assertEqual(kwargs['idempotence_key'], payment.idempotence_key)
        self.assertTrue(kwargs['payload']['confirmation']['return_url'].startswith(
            'https://example.com/rentals?payment=return&rental_id='
        ))

    @mock.patch('project.payments._request_yookassa')
    def test_pay_reuses_pending_payment(self, mock_request):
        mock_request.return_value = self._remote()
        first = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        second = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(first.data['id'], second.data['id'])
        self.assertEqual(first.data['confirmation_url'], second.data['confirmation_url'])
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(mock_request.call_count, 1)

    @mock.patch('project.payments._request_yookassa')
    def test_pay_already_paid_returns_succeeded_without_api(self, mock_request):
        payment = self._make_payment(status='succeeded')
        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], payment.id)
        self.assertEqual(response.data['status'], 'succeeded')
        mock_request.assert_not_called()
        self.assertEqual(Payment.objects.count(), 1)

    def test_pay_forbidden_for_owner(self):
        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._owner_auth())
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(Payment.objects.count(), 0)

    @mock.patch('project.payments._request_yookassa')
    def test_pay_only_confirmed_rental(self, mock_request):
        self.rental.status = 'pending'
        self.rental.save(update_fields=['status'])
        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        mock_request.assert_not_called()
        self.assertEqual(Payment.objects.count(), 0)

    @mock.patch('project.payments._request_yookassa')
    def test_pay_yookassa_error_marks_failed_and_allows_retry(self, mock_request):
        mock_request.side_effect = [
            payment_service.YooKassaError('Нет связи с ЮKassa'),
            self._remote(id='yk-payment-2'),
        ]
        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        failed = Payment.objects.get()
        self.assertEqual(failed.status, 'failed')
        self.assertIn('Нет связи', failed.error_message)
        self.assertTrue(AuditLog.objects.filter(action='payment.failed').exists())

        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['status'], 'pending')
        self.assertEqual(Payment.objects.count(), 2)
        self.assertEqual(
            Payment.objects.filter(status='failed').count(), 1
        )
        self.assertTrue(Payment.objects.filter(yookassa_payment_id='yk-payment-2').exists())

    @mock.patch('project.payments._request_yookassa')
    def test_pay_without_confirmation_url_marks_failed(self, mock_request):
        mock_request.return_value = self._remote(confirmation={})
        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'failed')
        self.assertIn('ссылк', payment.error_message)

    @mock.patch('project.payments._request_yookassa')
    def test_pay_with_wrong_amount_marks_failed(self, mock_request):
        mock_request.return_value = self._remote(amount={'value': '999.00', 'currency': 'RUB'})
        response = self.client.post(f'/rental/{self.rental.id}/pay/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'failed')
        self.assertIn('Сумма', payment.error_message)

    def test_start_requires_successful_payment_when_enabled(self):
        response = self.client.post(f'/rental/{self.rental.id}/start/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self._make_payment(status='pending')
        response = self.client.post(f'/rental/{self.rental.id}/start/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'confirmed')

        self._make_payment(status='succeeded', yookassa_payment_id='yk-payment-2')
        response = self.client.post(f'/rental/{self.rental.id}/start/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'active')
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'active')

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    def test_start_without_payment_when_disabled(self):
        response = self.client.post(f'/rental/{self.rental.id}/start/', **self._renter_auth())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'active')

    def test_patch_dates_blocked_while_payment_active(self):
        self._make_payment(status='pending')
        new_start = self.start_date + timedelta(days=10)
        new_end = new_start + timedelta(days=2)
        response = self.client.patch(
            f'/rental/{self.rental.id}/',
            {'start_date': new_start.isoformat(), 'end_date': new_end.isoformat()},
            format='json',
            **self._renter_auth(),
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.start_date, self.start_date)
        self.assertEqual(self.rental.end_date, self.end_date)

    def test_patch_dates_allowed_after_canceled_payment(self):
        self._make_payment(status='canceled')
        new_start = self.start_date + timedelta(days=10)
        new_end = new_start + timedelta(days=2)
        response = self.client.patch(
            f'/rental/{self.rental.id}/',
            {'start_date': new_start.isoformat(), 'end_date': new_end.isoformat()},
            format='json',
            **self._renter_auth(),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.start_date, new_start)
        self.assertEqual(self.rental.end_date, new_end)
        self.assertEqual(self.rental.total_price, Decimal('300.00'))

    @mock.patch('project.payments._request_yookassa')
    def test_sync_updates_status_and_marks_paid(self, mock_request):
        self._make_payment(status='pending')
        mock_request.return_value = self._remote(status='succeeded')
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'succeeded')
        self.assertIsNotNone(response.data['paid_at'])
        mock_request.assert_called_once_with('GET', 'payments/yk-payment-1')
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'succeeded')
        self.assertIsNotNone(payment.paid_at)
        self.assertTrue(AuditLog.objects.filter(action='payment.succeeded').exists())

    @mock.patch('project.payments._request_yookassa')
    def test_sync_already_succeeded_does_not_call_api(self, mock_request):
        self._make_payment(status='succeeded')
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'succeeded')
        mock_request.assert_not_called()

    def test_sync_requires_payment_to_exist(self):
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_sync_without_yookassa_id_returns_400(self):
        self._make_payment(status='failed', yookassa_payment_id=None)
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_sync_forbidden_for_outsider(self):
        self._make_payment(status='pending')
        outsider = User.objects.create_user(username='pay_outsider', password='pass123')
        tokens = get_tokens(outsider)
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/',
            HTTP_AUTHORIZATION=f'Bearer {tokens["access"]}',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    @mock.patch('project.payments._request_yookassa')
    def test_sync_allowed_for_owner(self, mock_request):
        self._make_payment(status='pending')
        mock_request.return_value = self._remote(status='succeeded')
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._owner_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'succeeded')

    @mock.patch('project.payments._request_yookassa')
    def test_sync_api_error_returns_502(self, mock_request):
        self._make_payment(status='pending')
        mock_request.side_effect = payment_service.YooKassaError('API недоступен')
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'pending')

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    def test_sync_disabled_returns_503(self):
        self._make_payment(status='pending')
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)

    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_webhook_verifies_payment_via_api_and_marks_paid(self, mock_fetch):
        self._make_payment(status='pending')
        mock_fetch.return_value = self._remote(status='succeeded')
        # Тело webhook намеренно содержит поддельные сумму и статус — сервер
        # должен ориентироваться только на ответ API ЮKassa
        response = self.client.post(
            reverse('yookassa_webhook'),
            {
                'event': 'payment.succeeded',
                'object': {
                    'id': 'yk-payment-1',
                    'status': 'succeeded',
                    'amount': {'value': '1.00', 'currency': 'RUB'},
                },
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_fetch.assert_called_once_with('yk-payment-1')
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'succeeded')
        self.assertIsNotNone(payment.paid_at)
        self.assertTrue(AuditLog.objects.filter(action='payment.succeeded').exists())

    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_webhook_does_not_trust_body_status(self, mock_fetch):
        self._make_payment(status='pending')
        # В теле webhook указан succeeded, но API ЮKassa сообщает canceled
        mock_fetch.return_value = self._remote(
            status='canceled',
            cancellation_details={'reason': 'canceled_by_user'},
        )
        response = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'payment.succeeded', 'object': {'id': 'yk-payment-1'}},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'canceled')
        self.assertEqual(payment.error_message, 'canceled_by_user')

    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_webhook_is_idempotent(self, mock_fetch):
        self._make_payment(status='pending')
        mock_fetch.return_value = self._remote(status='succeeded')
        payload = {'event': 'payment.succeeded', 'object': {'id': 'yk-payment-1'}}

        first = self.client.post(reverse('yookassa_webhook'), payload, format='json')
        payment = Payment.objects.get()
        paid_at = payment.paid_at
        second = self.client.post(reverse('yookassa_webhook'), payload, format='json')

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'succeeded')
        self.assertEqual(payment.paid_at, paid_at)
        self.assertEqual(Payment.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(action='payment.succeeded').count(), 1)

    def test_webhook_rejects_invalid_payload_and_unknown_payment(self):
        bad_event = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'payout.succeeded', 'object': {'id': 'yk-payment-1'}},
            format='json',
        )
        self.assertEqual(bad_event.status_code, status.HTTP_400_BAD_REQUEST)

        no_id = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'payment.succeeded', 'object': {}},
            format='json',
        )
        self.assertEqual(no_id.status_code, status.HTTP_400_BAD_REQUEST)

        unknown = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'payment.succeeded', 'object': {'id': 'yk-unknown'}},
            format='json',
        )
        self.assertEqual(unknown.status_code, status.HTTP_404_NOT_FOUND)

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    def test_webhook_disabled_returns_503(self):
        response = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'payment.succeeded', 'object': {'id': 'yk-payment-1'}},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)

    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_webhook_api_error_returns_502(self, mock_fetch):
        self._make_payment(status='pending')
        mock_fetch.side_effect = payment_service.YooKassaError('API недоступен')
        response = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'payment.succeeded', 'object': {'id': 'yk-payment-1'}},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'pending')

    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_webhook_payload_mismatch_returns_400(self, mock_fetch):
        self._make_payment(status='pending')
        mock_fetch.return_value = self._remote(status='succeeded', amount={'value': '1.00', 'currency': 'RUB'})
        response = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'payment.succeeded', 'object': {'id': 'yk-payment-1'}},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        payment = Payment.objects.get()
        self.assertEqual(payment.status, 'pending')


    def test_rental_detail_exposes_refund_fields(self):
        payment = self._make_payment(status='succeeded')
        response = self.client.get(f'/rental/{self.rental.id}/', **self._renter_auth())
        self.assertIsNone(response.data['refund_status'])
        self.assertFalse(response.data['is_refunded'])

        self._make_refund(payment, status='succeeded', yookassa_refund_id='yk-refund-1')
        response = self.client.get(f'/rental/{self.rental.id}/', **self._renter_auth())
        self.assertEqual(response.data['refund_status'], 'succeeded')
        self.assertTrue(response.data['is_refunded'])

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_paid_rental_refunds_and_cancels(self, mock_request):
        self._make_payment(status='succeeded')
        mock_request.return_value = self._remote_refund(status='succeeded')
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'canceled')
        self.assertEqual(response.data['refund_status'], 'succeeded')
        self.assertTrue(response.data['is_refunded'])

        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')
        refund = Refund.objects.get()
        self.assertEqual(refund.status, 'succeeded')
        self.assertEqual(refund.yookassa_refund_id, 'yk-refund-1')
        self.assertEqual(refund.amount, Decimal('300.00'))
        self.assertIsNotNone(refund.refunded_at)
        args, kwargs = mock_request.call_args
        self.assertEqual(args, ('POST', 'refunds'))
        self.assertEqual(kwargs['idempotence_key'], refund.idempotence_key)
        self.assertEqual(kwargs['payload']['payment_id'], 'yk-payment-1')
        self.assertEqual(kwargs['payload']['amount'], {'value': '300.00', 'currency': 'RUB'})
        mock_request.assert_called_once()
        for action in ('refund.created', 'refund.succeeded', 'rental.canceled'):
            self.assertTrue(AuditLog.objects.filter(action=action).exists(), action)

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_paid_rental_pending_refund_still_cancels(self, mock_request):
        self._make_payment(status='succeeded')
        mock_request.return_value = self._remote_refund(status='pending')
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'canceled')
        self.assertEqual(response.data['refund_status'], 'pending')
        self.assertFalse(response.data['is_refunded'])
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')
        self.assertEqual(Refund.objects.get().status, 'pending')

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_paid_rental_refund_error_keeps_status(self, mock_request):
        self._make_payment(status='succeeded')
        mock_request.side_effect = payment_service.YooKassaError('Нет связи с ЮKassa')
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertIn('Не удалось оформить возврат', response.data['detail'])
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'confirmed')
        refund = Refund.objects.get()
        self.assertEqual(refund.status, 'failed')
        self.assertIn('Нет связи', refund.error_message)
        self.assertTrue(AuditLog.objects.filter(action='refund.failed').exists())
        self.assertFalse(AuditLog.objects.filter(action='rental.canceled').exists())

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_paid_rental_retry_reuses_failed_refund_key(self, mock_request):
        self._make_payment(status='succeeded')
        mock_request.side_effect = [
            payment_service.YooKassaError('Нет связи'),
            self._remote_refund(status='pending'),
        ]
        first = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(first.status_code, status.HTTP_502_BAD_GATEWAY)
        refund = Refund.objects.get()
        key = refund.idempotence_key
        self.assertEqual(refund.status, 'failed')

        second = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(second.data['status'], 'canceled')
        self.assertEqual(Refund.objects.count(), 1)
        refund.refresh_from_db()
        self.assertEqual(refund.pk, Refund.objects.get().pk)
        self.assertEqual(refund.idempotence_key, key)
        self.assertEqual(refund.status, 'pending')
        self.assertEqual(mock_request.call_args.kwargs['idempotence_key'], key)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_remote_refund_canceled_then_new_attempt(self, mock_request):
        self._make_payment(status='succeeded')
        mock_request.side_effect = [
            self._remote_refund(
                status='canceled',
                cancellation_details={'reason': 'refund_canceled'},
            ),
            self._remote_refund(id='yk-refund-2', status='pending'),
        ]
        first = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(first.status_code, status.HTTP_502_BAD_GATEWAY)
        old = Refund.objects.get()
        self.assertEqual(old.status, 'canceled')
        self.assertEqual(old.error_message, 'refund_canceled')
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'confirmed')

        second = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        self.assertEqual(second.data['status'], 'canceled')
        self.assertEqual(Refund.objects.count(), 2)
        new = Refund.objects.exclude(pk=old.pk).get()
        self.assertNotEqual(new.idempotence_key, old.idempotence_key)
        self.assertEqual(new.yookassa_refund_id, 'yk-refund-2')
        self.assertEqual(new.status, 'pending')
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_unpaid_rental_without_payment(self, mock_request):
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'canceled')
        self.assertIsNone(response.data['refund_status'])
        self.assertFalse(response.data['is_refunded'])
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')
        self.assertEqual(Refund.objects.count(), 0)
        mock_request.assert_not_called()
        self.assertTrue(AuditLog.objects.filter(action='rental.canceled').exists())

    @mock.patch('project.payments.cancel_yookassa_payment')
    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_cancel_pending_payment_cancels_remote_payment_without_refund(
        self, mock_fetch, mock_cancel
    ):
        payment = self._make_payment(status='pending')
        mock_fetch.return_value = self._remote(status='pending')
        mock_cancel.return_value = self._remote(
            status='canceled', cancellation_details={'reason': 'canceled_by_user'}
        )
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'canceled')
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'canceled')
        self.assertEqual(Refund.objects.count(), 0)
        mock_fetch.assert_called_once_with('yk-payment-1')
        mock_cancel.assert_called_once_with('yk-payment-1')

    @mock.patch('project.payments._request_yookassa')
    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_cancel_syncs_pending_payment_that_became_succeeded(
        self, mock_fetch, mock_request
    ):
        payment = self._make_payment(status='pending')
        mock_fetch.return_value = self._remote(status='succeeded')
        mock_request.return_value = self._remote_refund(status='pending')
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'canceled')
        self.assertEqual(response.data['refund_status'], 'pending')
        payment.refresh_from_db()
        self.assertEqual(payment.status, 'succeeded')
        self.assertEqual(Refund.objects.count(), 1)
        self.assertEqual(Refund.objects.get().status, 'pending')
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')

    @mock.patch('project.payments.fetch_yookassa_payment')
    def test_cancel_pending_payment_api_error_keeps_rental(self, mock_fetch):
        self._make_payment(status='pending')
        mock_fetch.side_effect = payment_service.YooKassaError('API недоступен')
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertIn('Не удалось отменить платёж', response.data['detail'])
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'confirmed')
        self.assertEqual(Refund.objects.count(), 0)

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    @mock.patch('project.payments._request_yookassa')
    def test_cancel_paid_rental_disabled_returns_503(self, mock_request):
        self._make_payment(status='succeeded')
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'confirmed')
        self.assertEqual(Refund.objects.count(), 0)
        mock_request.assert_not_called()

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    @mock.patch('project.payments._request_yookassa')
    def test_cancel_pending_payment_disabled_returns_503(self, mock_request):
        self._make_payment(status='pending')
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'confirmed')
        self.assertEqual(Refund.objects.count(), 0)
        mock_request.assert_not_called()

    @override_settings(YOOKASSA_SHOP_ID='', YOOKASSA_SECRET_KEY='')
    def test_cancel_unpaid_without_payment_disabled_allowed(self):
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')

    def test_cancel_forbidden_for_outsider(self):
        self._make_payment(status='succeeded')
        outsider = User.objects.create_user(username='cancel_outsider', password='pass123')
        tokens = get_tokens(outsider)
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/',
            HTTP_AUTHORIZATION=f'Bearer {tokens["access"]}',
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'confirmed')
        self.assertEqual(Refund.objects.count(), 0)

    def test_cancel_allowed_for_owner(self):
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._owner_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')

    def test_cancel_active_or_completed_rental_returns_400(self):
        for rental_status in ('active', 'completed'):
            with self.subTest(rental_status=rental_status):
                self.rental.status = rental_status
                self.rental.save(update_fields=['status'])
                response = self.client.post(
                    f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.rental.refresh_from_db()
                self.assertEqual(self.rental.status, rental_status)
                self.assertEqual(Refund.objects.count(), 0)

    def test_cancel_already_canceled_unpaid_returns_400(self):
        self.rental.status = 'canceled'
        self.rental.save(update_fields=['status'])
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['detail'], 'Аренда уже отменена')

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_already_canceled_with_active_refund_returns_400(self, mock_request):
        payment = self._make_payment(status='succeeded')
        self._make_refund(payment, status='pending', yookassa_refund_id='yk-refund-1')
        self.rental.status = 'canceled'
        self.rental.save(update_fields=['status'])
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Возврат уже оформлен', response.data['detail'])
        mock_request.assert_not_called()
        self.assertEqual(Refund.objects.count(), 1)

    @mock.patch('project.payments._request_yookassa')
    def test_cancel_already_canceled_with_failed_refund_retries(self, mock_request):
        payment = self._make_payment(status='succeeded')
        old = self._make_refund(
            payment, status='failed', error_message='Нет связи', yookassa_refund_id=None
        )
        self.rental.status = 'canceled'
        self.rental.save(update_fields=['status'])
        mock_request.return_value = self._remote_refund(status='pending')
        response = self.client.post(
            f'/rental/{self.rental.id}/cancel/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['refund_status'], 'pending')
        self.assertEqual(Refund.objects.count(), 1)
        old.refresh_from_db()
        self.assertEqual(old.status, 'pending')
        self.assertEqual(old.yookassa_refund_id, 'yk-refund-1')
        self.assertEqual(
            mock_request.call_args.kwargs['idempotence_key'], old.idempotence_key
        )

    @mock.patch('project.payments._request_yookassa')
    def test_sync_updates_pending_refund(self, mock_request):
        payment = self._make_payment(status='succeeded')
        refund = self._make_refund(
            payment, status='pending', yookassa_refund_id='yk-refund-1'
        )
        mock_request.return_value = self._remote_refund(status='succeeded')
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'succeeded')
        self.assertEqual(response.data['refund_status'], 'succeeded')
        self.assertEqual(response.data['refund_amount'], '300.00')
        self.assertEqual(response.data['refund_id'], 'yk-refund-1')
        mock_request.assert_called_once_with('GET', 'refunds/yk-refund-1')
        refund.refresh_from_db()
        self.assertEqual(refund.status, 'succeeded')
        self.assertIsNotNone(refund.refunded_at)
        self.assertTrue(AuditLog.objects.filter(action='refund.succeeded').exists())

    @mock.patch('project.payments._request_yookassa')
    def test_sync_refund_api_error_returns_502(self, mock_request):
        payment = self._make_payment(status='succeeded')
        self._make_refund(payment, status='pending', yookassa_refund_id='yk-refund-1')
        mock_request.side_effect = payment_service.YooKassaError('API недоступен')
        response = self.client.post(
            f'/rental/{self.rental.id}/payment/sync/', **self._renter_auth()
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(Refund.objects.get().status, 'pending')

    @mock.patch('project.payments.fetch_yookassa_refund')
    def test_webhook_refund_succeeded_updates_refund_and_cancels_rental(self, mock_fetch):
        payment = self._make_payment(status='succeeded')
        refund = self._make_refund(
            payment, status='pending', yookassa_refund_id='yk-refund-1'
        )
        mock_fetch.return_value = self._remote_refund(status='succeeded')
        # Тело webhook намеренно врёт про статус и сумму — сервер верит только API
        response = self.client.post(
            reverse('yookassa_webhook'),
            {
                'event': 'refund.succeeded',
                'object': {
                    'id': 'yk-refund-1',
                    'status': 'canceled',
                    'amount': {'value': '1.00', 'currency': 'RUB'},
                },
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_fetch.assert_called_once_with('yk-refund-1')
        refund.refresh_from_db()
        self.assertEqual(refund.status, 'succeeded')
        self.assertIsNotNone(refund.refunded_at)
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')
        self.assertTrue(AuditLog.objects.filter(action='refund.succeeded').exists())
        self.assertTrue(AuditLog.objects.filter(action='rental.canceled').exists())

    @mock.patch('project.payments.fetch_yookassa_refund')
    def test_webhook_refund_canceled_saves_reason(self, mock_fetch):
        payment = self._make_payment(status='succeeded')
        refund = self._make_refund(
            payment, status='pending', yookassa_refund_id='yk-refund-1'
        )
        self.rental.status = 'canceled'
        self.rental.save(update_fields=['status'])
        mock_fetch.return_value = self._remote_refund(
            status='canceled',
            cancellation_details={'reason': 'refund_canceled'},
        )
        response = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'refund.canceled', 'object': {'id': 'yk-refund-1'}},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        refund.refresh_from_db()
        self.assertEqual(refund.status, 'canceled')
        self.assertEqual(refund.error_message, 'refund_canceled')
        self.rental.refresh_from_db()
        self.assertEqual(self.rental.status, 'canceled')

    @mock.patch('project.payments.fetch_yookassa_refund')
    def test_webhook_refund_api_error_returns_502(self, mock_fetch):
        payment = self._make_payment(status='succeeded')
        self._make_refund(payment, status='pending', yookassa_refund_id='yk-refund-1')
        mock_fetch.side_effect = payment_service.YooKassaError('API недоступен')
        response = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'refund.succeeded', 'object': {'id': 'yk-refund-1'}},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(Refund.objects.get().status, 'pending')

    def test_webhook_unknown_refund_returns_404(self):
        response = self.client.post(
            reverse('yookassa_webhook'),
            {'event': 'refund.succeeded', 'object': {'id': 'yk-refund-unknown'}},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class HealthAndDocsTests(TestCase):
    # Служебные эндпоинты для деплоя: health-check и переключатель Swagger.

    def test_health_check_ok(self):
        response = self.client.get(reverse('health'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok', 'database': 'ok'})

    @mock.patch('avto.views.connection')
    def test_health_check_database_error(self, mock_connection):
        mock_connection.cursor.side_effect = DatabaseError('down')
        response = self.client.get(reverse('health'))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'status': 'error', 'database': 'unavailable'})

    @override_settings(ENABLE_API_DOCS=False)
    def test_docs_disabled_returns_404(self):
        response = self.client.get(reverse('schema-swagger-ui'))
        self.assertEqual(response.status_code, 404)

    @override_settings(ENABLE_API_DOCS=True)
    def test_docs_enabled_returns_200(self):
        response = self.client.get(reverse('schema-swagger-ui'))
        self.assertEqual(response.status_code, 200)
