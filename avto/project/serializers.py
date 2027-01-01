# Сериализаторы — преобразуют данные между Python/БД и JSON (API)
# Валидируют входящие данные, определяют какие поля отдавать клиенту

from rest_framework import serializers
from rest_framework_simplejwt.tokens import RefreshToken
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from datetime import date

from .models import User, Car, CarImage, CarUnavailableDate, Rental, Payment, Feedback, Favorite, Chat, ChatMessage, Complaint, VerificationCode, AuditLog, PAYMENT_ACTIVE_STATUSES
from .payments import payments_enabled

# Ограничения на загружаемые фото автомобиля
MAX_IMAGE_SIZE = 5 * 1024 * 1024  # 5 МБ на файл
MAX_CAR_IMAGES = 10               # Не больше 10 фото на машину


# Проверка пароля штатными валидаторами Django (AUTH_PASSWORD_VALIDATORS).
# Возвращает ошибку в формате DRF для конкретного поля.
def check_password_strength(password, user=None, field='password'):
    try:
        validate_password(password, user=user)
    except DjangoValidationError as exc:
        raise serializers.ValidationError({field: list(exc.messages)})


# Общая проверка файла изображения (размер и тип)
def validate_image_file(file):
    if file.size > MAX_IMAGE_SIZE:
        raise serializers.ValidationError('Размер фото не должен превышать 5 МБ')
    content_type = getattr(file, 'content_type', '')
    if content_type and not content_type.startswith('image/'):
        raise serializers.ValidationError('Можно загружать только изображения')


def normalize_unique_email(value, instance_id=None):
    value = (value or '').strip().lower()
    if not value:
        return value
    queryset = User.objects.filter(email__iexact=value)
    if instance_id:
        queryset = queryset.exclude(pk=instance_id)
    if queryset.exists():
        raise serializers.ValidationError('Пользователь с таким email уже существует')
    return value


# Сериализатор регистрации нового пользователя
# Принимает: username, email, password, phone_number, is_owner
# Создаёт пользователя в БД с захэшированным паролем
class RegisterSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ('username', 'email', 'password', 'phone_number', 'is_owner')
        extra_kwargs = {'password': {'write_only': True}}  # Пароль только на вход, никогда не возвращается

    def validate_email(self, value):
        # Проверка: email не должен быть занят (без учёта регистра)
        return normalize_unique_email(value)

    def validate(self, data):
        # Пароль проверяем теми же валидаторами, что и Django (длина, словарь, цифры)
        user = User(username=data.get('username', ''), email=data.get('email', ''))
        check_password_strength(data.get('password', ''), user=user)
        return data

    def create(self, validated_data):
        # Создание пользователя с правильным хэшированием пароля
        password = validated_data.pop('password')
        user = User(**validated_data)
        user.set_password(password)  # Хэширует пароль (не хранит в открытом виде)
        user.save()
        return user


# Сериализатор логина. Проверяет логин/пароль, возвращает JWT-токены
class CustomLoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True)

    def validate(self, data):
        # Поиск пользователя и проверка пароля
        username = data.get('username')
        password = data.get('password')

        try:
            user = User.objects.get(username=username)
        except User.DoesNotExist:
            raise serializers.ValidationError({'username': 'Пользователь с таким именем не найден'})

        if not user.check_password(password):
            raise serializers.ValidationError({'password': 'Неверный пароль'})

        if not user.is_active:
            raise serializers.ValidationError({'username': 'Пользователь заблокирован'})

        self.context['user'] = user
        return data

    def to_representation(self, instance):
        # Формирование ответа с JWT-токенами
        user = self.context['user']
        refresh = RefreshToken.for_user(user)

        return {
            'user': {
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'is_owner': user.is_owner,
                'is_renter': user.is_renter,
                'is_staff': user.is_staff,  # Только для чтения: фронту нужен редирект админа на дашборд
            },
            'access': str(refresh.access_token),   # Токен доступа (короткоживущий)
            'refresh': str(refresh),               # Токен обновления (долгоживущий)
        }


# Сериализатор логаута. Принимает refresh-токен и проверяет его валидность
class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()

    def validate(self, attrs):
        token = attrs.get('refresh')
        try:
            RefreshToken(token)  # Просто проверяем что токен валидный
        except Exception:
            raise serializers.ValidationError({'refresh': 'Невалидный токен'})
        return attrs


# Сериализатор профиля пользователя (детальная информация)
# Показывает рейтинги, возраст, стаж — вычисляемые поля
class UserSerializer(serializers.ModelSerializer):
    # ReadOnlyField — поле только для чтения, клиент не может его изменить
    renter_rating = serializers.ReadOnlyField()
    renter_rating_count = serializers.ReadOnlyField()
    owner_rating = serializers.ReadOnlyField()
    owner_rating_count = serializers.ReadOnlyField()
    age = serializers.ReadOnlyField()
    driving_experience = serializers.ReadOnlyField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'first_name', 'last_name', 'email', 'phone_number',
            'is_owner', 'is_renter', 'avatar', 'bio', 'date_of_birth', 'age',
            'driving_license_number', 'driving_license_date', 'driving_experience',
            'languages', 'email_verified', 'phone_verified', 'is_verified',
            'renter_rating', 'renter_rating_count', 'owner_rating', 'owner_rating_count',
            'created_date'
        ]
        # Флаги подтверждения меняет только система (коды, админ) — не сам пользователь
        read_only_fields = ['email_verified', 'phone_verified', 'is_verified', 'created_date']

    def validate_email(self, value):
        return normalize_unique_email(value, self.instance.pk if self.instance else None)


# Сериализатор для массовой загрузки фото
class CarImageBulkUploadSerializer(serializers.Serializer):
    car_id = serializers.IntegerField()

    def validate_car_id(self, value):
        request = self.context.get('request')
        if not Car.objects.filter(id=value, owner=request.user).exists():
            raise serializers.ValidationError('Автомобиль не найден или вы не владелец')
        return value

    def validate(self, attrs):
        request = self.context['request']
        car = Car.objects.get(id=attrs['car_id'])
        files = request.FILES.getlist('images')
        if not files:
            raise serializers.ValidationError({'images': 'Не загружено ни одного файла'})
        if car.images.count() + len(files) > MAX_CAR_IMAGES:
            raise serializers.ValidationError(
                {'images': f'У автомобиля может быть не больше {MAX_CAR_IMAGES} фото'}
            )
        for f in files:
            try:
                validate_image_file(f)
            except serializers.ValidationError as exc:
                raise serializers.ValidationError({'images': exc.detail})
        return attrs

    def create(self, validated_data):
        car = Car.objects.get(id=validated_data['car_id'])
        files = self.context['request'].FILES.getlist('images')
        # Если у машины ещё нет фото — первое загруженное станет основным
        first_is_main = not car.images.exists() and not car.image
        images = []
        for i, f in enumerate(files):
            images.append(CarImage.objects.create(car=car, image=f, is_main=(first_is_main and i == 0)))
        return images


# Сериализатор изображений автомобиля
class CarImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = CarImage
        fields = ['id', 'image', 'is_main', 'created_date']

    def validate_image(self, value):
        validate_image_file(value)
        return value


# Сериализатор заблокированных дат (владелец вручную блокирует дни)
class CarUnavailableDateSerializer(serializers.ModelSerializer):
    class Meta:
        model = CarUnavailableDate
        fields = ['id', 'start_date', 'end_date', 'reason', 'created_date']

    def validate(self, data):
        start = data.get('start_date') or (self.instance.start_date if self.instance else None)
        end = data.get('end_date') or (self.instance.end_date if self.instance else None)
        if start and end and end < start:
            raise serializers.ValidationError(
                {'end_date': 'Дата окончания не может быть раньше даты начала'}
            )
        return data


# Сериализатор для списка автомобилей (краткая информация)
class CarListSerializer(serializers.ModelSerializer):
    owner = UserSerializer(read_only=True)                                               # Информация о владельце (только чтение)
    owner_id = serializers.PrimaryKeyRelatedField(                                      # ID владельца (только запись)
        queryset=User.objects.all(),
        write_only=True,
        required=False,
        source='owner',
    )
    average_rating = serializers.ReadOnlyField()                                        # Средний рейтинг
    feedbacks_count = serializers.ReadOnlyField()                                       # Количество отзывов
    images = CarImageSerializer(many=True, read_only=True)                              # Доп. фото
    image = serializers.SerializerMethodField()                                         # Основное фото (is_main → car.image → первое)

    def get_image(self, obj):
        request = self.context.get('request')
        main = obj.images.filter(is_main=True).first()
        if main:
            return request.build_absolute_uri(main.image.url) if request else main.image.url
        if obj.image:
            return request.build_absolute_uri(obj.image.url) if request else obj.image.url
        first = obj.images.first()
        if first:
            return request.build_absolute_uri(first.image.url) if request else first.image.url
        return None

    class Meta:
        model = Car
        fields = [
            'id', 'brand', 'model_name', 'year', 'fuel_type', 'transmission',
            'mileage', 'price_per_day', 'description', 'location', 'image', 'images',
            'owner', 'owner_id', 'is_available', 'average_rating', 'feedbacks_count',
            'min_age', 'min_driving_experience', 'deposit', 'created_date',
        ]
        read_only_fields = ['owner']  # Владелец автоматически проставляется из запроса


# Сериализатор для детальной страницы автомобиля
class CarDetailSerializer(serializers.ModelSerializer):
    owner = UserSerializer(read_only=True)
    average_rating = serializers.ReadOnlyField()
    feedbacks_count = serializers.ReadOnlyField()
    images = CarImageSerializer(many=True, read_only=True)
    unavailable_dates = CarUnavailableDateSerializer(many=True, read_only=True)  # Заблокированные даты
    image = serializers.SerializerMethodField()  # Основное фото (is_main → car.image → первое)

    def get_image(self, obj):
        request = self.context.get('request')
        main = obj.images.filter(is_main=True).first()
        if main:
            return request.build_absolute_uri(main.image.url) if request else main.image.url
        if obj.image:
            return request.build_absolute_uri(obj.image.url) if request else obj.image.url
        first = obj.images.first()
        if first:
            return request.build_absolute_uri(first.image.url) if request else first.image.url
        return None

    class Meta:
        model = Car
        fields = [
            'id', 'brand', 'model_name', 'year', 'fuel_type', 'transmission',
            'mileage', 'price_per_day', 'description', 'location', 'image',
            'images', 'unavailable_dates', 'owner', 'is_available',
            'average_rating', 'feedbacks_count', 'min_age', 'min_driving_experience',
            'deposit', 'cancellation_policy', 'created_date',
        ]


# Общая проверка дат аренды. Используется и при создании (RentalListSerializer),
# и при изменении дат существующей аренды (RentalDetailSerializer), чтобы
# продление не «перекрыло» уже занятые другим человеком даты.
# data — словарь валидированных полей (start_date/end_date/car), instance —
# текущая аренда при обновлении (её даты не считаем пересечением).
def validate_rental_dates(data, instance=None):
    # При PATCH (частичное обновление) в data приходят только изменённые поля,
    # поэтому недостающие даты подставляем из текущей записи
    start = data.get('start_date') or (instance.start_date if instance else None)
    end = data.get('end_date') or (instance.end_date if instance else None)

    if not (start and end):
        return data

    # Дата начала не может быть в прошлом
    if start < date.today():
        raise serializers.ValidationError(
            {'start_date': 'Дата начала не может быть в прошлом'}
        )
    # Дата окончания должна быть позже даты начала
    if end <= start:
        raise serializers.ValidationError(
            {'end_date': 'Дата окончания должна быть после даты начала'}
        )

    # Машина: при создании она приходит в data, при обновлении берём из instance
    car = data.get('car') or (instance.car if instance else None)

    if car:
        # Блокируем строку машины на время транзакции (ATOMIC_REQUESTS): если два
        # запроса одновременно бронируют одну машину, второй подождёт, пока первый
        # закоммитится, и уже увидит его бронь в проверке ниже. Иначе оба могли бы
        # пройти проверку «не пересекается» и создать двойное бронирование.
        # select_for_update работает на PostgreSQL/MySQL; на SQLite это no-op
        # (дев-режим, там нет блокировок строк).
        car = Car.objects.select_for_update().get(pk=car.pk)

        # Проверка пересечения с другими арендами
        overlapping_rentals = Rental.objects.filter(
            car=car,
            status__in=['pending', 'confirmed', 'active']
        ).exclude(end_date__lt=start).exclude(start_date__gt=end)

        if instance:
            overlapping_rentals = overlapping_rentals.exclude(id=instance.id)

        if overlapping_rentals.exists():
            raise serializers.ValidationError(
                {'car': 'Автомобиль уже забронирован на выбранные даты'}
            )

        # Проверка пересечения с заблокированными владельцем датами
        unavailable_dates = CarUnavailableDate.objects.filter(car=car
        ).exclude(end_date__lt=start).exclude(start_date__gt=end)

        if unavailable_dates.exists():
            raise serializers.ValidationError(
                {'car': 'Владелец заблокировал эти даты'}
            )

    return data


def full_years_since(start, on_date):
    if not start or not on_date:
        return None
    years = on_date.year - start.year - (
        (on_date.month, on_date.day) < (start.month, start.day)
    )
    return max(years, 0)


# Проверка, что арендатор допущен к машине: подтверждённая личность,
# возраст и стаж вождения на дату начала аренды.
def validate_renter_eligibility(user, car, start_date):
    if not user.is_verified:
        raise serializers.ValidationError(
            {'detail': 'Для бронирования необходимо подтвердить личность'}
        )

    age = full_years_since(user.date_of_birth, start_date)
    if age is None:
        raise serializers.ValidationError(
            {'date_of_birth': 'Укажите дату рождения в профиле'}
        )
    if age < car.min_age:
        raise serializers.ValidationError(
            {'date_of_birth': f'Минимальный возраст для этого автомобиля — {car.min_age} лет'}
        )

    experience = full_years_since(user.driving_license_date, start_date)
    if experience is None:
        raise serializers.ValidationError(
            {'driving_license_date': 'Укажите дату получения прав в профиле'}
        )
    if experience < car.min_driving_experience:
        raise serializers.ValidationError(
            {'driving_license_date': f'Минимальный стаж вождения для этого автомобиля — {car.min_driving_experience} лет'}
        )


# Сериализатор платежа ЮKassa (только чтение — платежи создаёт сервер)
class PaymentSerializer(serializers.ModelSerializer):
    refund_status = serializers.CharField(read_only=True)
    refund_amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, read_only=True, allow_null=True
    )
    refund_id = serializers.CharField(read_only=True)

    class Meta:
        model = Payment
        fields = [
            'id', 'status', 'amount', 'currency', 'confirmation_url',
            'paid_at', 'error_message', 'created_date', 'updated_date',
            'refund_status', 'refund_amount', 'refund_id',
        ]
        read_only_fields = fields


# Сериализатор аренды (создание и список)
class RentalListSerializer(serializers.ModelSerializer):
    car = CarListSerializer(read_only=True)                                      # Данные о машине
    renter = UserSerializer(read_only=True)                                      # Данные об арендаторе
    car_id = serializers.PrimaryKeyRelatedField(                                 # ID машины (только запись)
        queryset=Car.objects.all(),                                              # Проверка пересечений дат — в validate()
        write_only=True,
        source='car',
    )
    # Информация об оплате и возврате (вычисляется на сервере, только чтение)
    payment_status = serializers.CharField(read_only=True)
    is_paid = serializers.BooleanField(read_only=True)
    refund_status = serializers.CharField(read_only=True)
    is_refunded = serializers.BooleanField(read_only=True)
    payments_enabled = serializers.SerializerMethodField()

    class Meta:
        model = Rental
        fields = [
            'id', 'car', 'car_id', 'renter',
            'start_date', 'end_date', 'total_price', 'status', 'created_date',
            'payment_status', 'is_paid', 'refund_status', 'is_refunded',
            'payments_enabled',
        ]
        read_only_fields = ['renter', 'total_price', 'status']  # Проставляются автоматически

    def get_payments_enabled(self, obj):
        # Показывает фронтенду, нужно ли требовать оплату (заданы ли ключи ЮKassa)
        return payments_enabled()

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        # Скрываем цену аренды от админа: это маркетплейс, доходы пользователей
        # анонимны. Владелец и арендатор свою цену видят, админ — нет.
        if request and getattr(request.user, 'is_staff', False):
            fields.pop('total_price', None)
        return fields

    def validate(self, data):
        # Нельзя арендовать собственную машину (защита от самобронирования)
        request = self.context.get('request')
        car = data.get('car')
        if not self.instance and car and request and car.owner_id == request.user.id:
            raise serializers.ValidationError({'car_id': 'Нельзя арендовать собственную машину'})

        # Проверка дат и доступности автомобиля (общая логика — в validate_rental_dates)
        data = validate_rental_dates(data, self.instance)

        # Требования к арендатору проверяем при создании брони
        if not self.instance and car and request and request.user.is_authenticated:
            validate_renter_eligibility(request.user, car, data.get('start_date'))

        return data

    def create(self, validated_data):
        # Автоматический расчёт итоговой цены: цена_за_день * количество_дней
        car = validated_data['car']
        start = validated_data['start_date']
        end = validated_data['end_date']
        days = (end - start).days + 1
        validated_data['total_price'] = car.price_per_day * days
        return super().create(validated_data)


# Сериализатор для детальной страницы аренды
class RentalDetailSerializer(serializers.ModelSerializer):
    car = CarDetailSerializer(read_only=True)
    renter = UserSerializer(read_only=True)
    payment_status = serializers.CharField(read_only=True)
    is_paid = serializers.BooleanField(read_only=True)
    refund_status = serializers.CharField(read_only=True)
    is_refunded = serializers.BooleanField(read_only=True)
    payments_enabled = serializers.SerializerMethodField()

    class Meta:
        model = Rental
        fields = [
            'id', 'car', 'renter',
            'start_date', 'end_date', 'total_price', 'status', 'created_date',
            'payment_status', 'is_paid', 'refund_status', 'is_refunded',
            'payments_enabled',
        ]
        # status/total_price/renter менять через PATCH нельзя:
        # статусы меняются только через /confirm/, /reject/, /start/, /complete/,
        # цена всегда пересчитывается автоматически из дат (см. update ниже)
        read_only_fields = ['renter', 'total_price', 'status']

    def get_payments_enabled(self, obj):
        return payments_enabled()

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        # Скрываем цену аренды от админа (см. RentalListSerializer)
        if request and getattr(request.user, 'is_staff', False):
            fields.pop('total_price', None)
        return fields

    def validate(self, data):
        # Даты завершённой или отменённой аренды менять нельзя
        if self.instance and self.instance.status in ['completed', 'canceled'] and (
            'start_date' in data or 'end_date' in data
        ):
            raise serializers.ValidationError(
                'Нельзя изменять даты завершённой или отменённой аренды'
            )

        # Нельзя менять даты, если по аренде уже создан платёж:
        # сумма платежа зафиксирована в ЮKassa и должна совпадать с арендой
        if self.instance and ('start_date' in data or 'end_date' in data):
            if self.instance.payments.filter(status__in=PAYMENT_ACTIVE_STATUSES).exists():
                raise serializers.ValidationError(
                    'Нельзя изменять даты аренды после создания платежа'
                )

        # Проверка пересечений дат при продлении/изменении аренды
        return validate_rental_dates(data, self.instance)

    def update(self, instance, validated_data):
        # При изменении дат пересчитываем цену (цена_за_день × дни)
        start = validated_data.get('start_date', instance.start_date)
        end = validated_data.get('end_date', instance.end_date)
        days = (end - start).days + 1
        validated_data['total_price'] = instance.car.price_per_day * days
        return super().update(instance, validated_data)


# Сериализатор отзыва
class FeedbackSerializer(serializers.ModelSerializer):
    rental = RentalListSerializer(read_only=True)
    author = UserSerializer(read_only=True)
    rental_id = serializers.PrimaryKeyRelatedField(  # ID аренды (только запись)
        queryset=Rental.objects.all(),
        write_only=True,
        source='rental',
    )

    class Meta:
        model = Feedback
        fields = [
            'id', 'rental', 'rental_id', 'feedback_type',
            'author', 'rating', 'comment', 'created_date',
        ]
        read_only_fields = ['author']

    def validate(self, data):
        # Проверка: отзыв только для завершённой аренды, и только участник может писать.
        # При PATCH недостающие поля берём из текущего отзыва, чтобы подменой
        # rental_id или feedback_type нельзя было обойти проверки.
        request = self.context.get('request')
        rental = data.get('rental') or (self.instance.rental if self.instance else None)
        feedback_type = data.get('feedback_type') or (self.instance.feedback_type if self.instance else None)

        if rental and feedback_type:
            if rental.status != 'completed':
                raise serializers.ValidationError('Вы можете оставлять отзывы только для завершенных аренд')

            if feedback_type == 'car':
                if rental.renter != request.user:
                    raise serializers.ValidationError('Только арендатор может оставить отзыв на автомобиль')
            elif feedback_type == 'renter':
                if rental.car.owner != request.user:
                    raise serializers.ValidationError('Только владелец может оставить отзыв на арендатора')
            else:
                raise serializers.ValidationError('Неверный тип отзыва')

            # Проверка на повторный отзыв (при редактировании не считаем сам отзыв дублем)
            duplicates = Feedback.objects.filter(
                rental=rental, feedback_type=feedback_type, author=request.user
            )
            if self.instance:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            if duplicates.exists():
                raise serializers.ValidationError('Вы уже оставили отзыв')

        return data

    def create(self, validated_data):
        validated_data['author'] = self.context['request'].user
        return super().create(validated_data)


# Сериализатор избранного
class FavoriteSerializer(serializers.ModelSerializer):
    car = CarListSerializer(read_only=True)
    car_id = serializers.PrimaryKeyRelatedField(
        queryset=Car.objects.all(),
        write_only=True,
        source='car',
    )

    class Meta:
        model = Favorite
        fields = ['id', 'car', 'car_id', 'created_date']


# Сериализатор сообщения в чате
class ChatMessageSerializer(serializers.ModelSerializer):
    sender = UserSerializer(read_only=True)

    class Meta:
        model = ChatMessage
        fields = ['id', 'sender', 'message', 'is_read', 'created_date']


# Сериализатор чата (с вложенными сообщениями)
class ChatSerializer(serializers.ModelSerializer):
    rental = RentalListSerializer(read_only=True)
    messages = ChatMessageSerializer(many=True, read_only=True)

    class Meta:
        model = Chat
        fields = ['id', 'rental', 'messages', 'created_date']


# Сериализатор жалобы
class ComplaintSerializer(serializers.ModelSerializer):
    author = UserSerializer(read_only=True)
    target_user = UserSerializer(read_only=True)
    target_user_id = serializers.PrimaryKeyRelatedField(  # ID пользователя на кого жалуются
        queryset=User.objects.all(),
        write_only=True,
        source='target_user',
    )

    class Meta:
        model = Complaint
        fields = [
            'id', 'author', 'target_user', 'target_user_id', 'rental',
            'reason', 'description', 'status', 'admin_response',
            'created_date', 'updated_date'
        ]
        read_only_fields = ['author', 'status', 'admin_response']


# Сериализатор админа для управления пользователями.
# В отличие от UserSerializer, позволяет менять блокировку (is_active),
# верификацию (is_verified) и роли (is_owner/is_renter).
# is_staff — read_only: выдавать права админа может только суперпользователь
# через Django-админку (защита от эскалации прав через API).
class AdminUserSerializer(serializers.ModelSerializer):
    age = serializers.ReadOnlyField()
    driving_experience = serializers.ReadOnlyField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'first_name', 'last_name', 'email', 'phone_number',
            'is_active', 'is_owner', 'is_renter', 'is_staff',
            'is_verified', 'email_verified', 'phone_verified',
            'age', 'driving_experience', 'created_date',
        ]
        extra_kwargs = {'is_staff': {'read_only': True}}

    def validate_email(self, value):
        return normalize_unique_email(value, self.instance.pk if self.instance else None)


# Сериализатор админа для жалоб.
# У обычного пользователя status и admin_response — read_only,
# админ же может менять статус жалобы и писать ответ.
class AdminComplaintSerializer(serializers.ModelSerializer):
    author = UserSerializer(read_only=True)
    target_user = UserSerializer(read_only=True)

    class Meta:
        model = Complaint
        fields = [
            'id', 'author', 'target_user', 'rental',
            'reason', 'description', 'status', 'admin_response',
            'created_date', 'updated_date'
        ]
        read_only_fields = ['author', 'target_user', 'rental']


# Сериализатор записи журнала аудита (только чтение — записи создаются системой)
class AuditLogSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True, default=None)

    class Meta:
        model = AuditLog
        fields = ['id', 'user', 'username', 'action', 'model_name', 'object_id', 'details', 'created_date']


# Сериализатор запроса кода верификации
class VerificationCodeSerializer(serializers.Serializer):
    verification_type = serializers.ChoiceField(choices=['email', 'phone'])


# Сериализатор подтверждения кода верификации
class VerificationConfirmSerializer(serializers.Serializer):
    verification_type = serializers.ChoiceField(choices=['email', 'phone'])
    code = serializers.CharField(max_length=6)


# Сериализатор запроса сброса пароля (принимает email).
# Существование email НЕ проверяем в сериализаторе — иначе можно перебором
# узнать, какие почты зарегистрированы (см. PasswordResetRequestAPIView).
class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()


# Сериализатор подтверждения сброса пароля (код + новый пароль).
# Существование пользователя проверяет view и отвечает одинаково в любом случае.
class PasswordResetConfirmSerializer(serializers.Serializer):
    email = serializers.EmailField()
    code = serializers.CharField(max_length=6)
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate(self, data):
        user = User.objects.filter(email__iexact=data['email']).first()
        check_password_strength(data['new_password'], user=user, field='new_password')
        return data


# Сериализатор смены пароля авторизованного пользователя (старый + новый пароль)
class PasswordChangeSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate_old_password(self, value):
        request = self.context.get('request')
        if not request.user.check_password(value):
            raise serializers.ValidationError('Старый пароль неверный')
        return value

    def validate(self, data):
        request = self.context.get('request')
        check_password_strength(data['new_password'], user=request.user, field='new_password')
        return data
