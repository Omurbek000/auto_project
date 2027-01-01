# Маршруты API. Каждый path связывает URL с View-классом
# Все эндпоинты доступны после /, например /register/, /car/ и тд

from django.urls import path, include
from rest_framework import routers
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    RegisterView, CustomLoginView, LogoutView,
    UserProfileListAPIView, UserProfileDetailAPIView,
    SendVerificationCodeAPIView, ConfirmVerificationCodeAPIView,
    CarListAPIView, CarOwnerListAPIView, CarAvailableAPIView,
    CarDetailAPIView, CarUnavailableDateAPIView, CarUnavailableDateDeleteAPIView,
    CarImageUploadAPIView, CarImageBulkUploadAPIView, CarImageDeleteAPIView, CarImageSetMainAPIView,
    CarCalendarAPIView,
    FavoriteListAPIView, FavoriteDeleteAPIView,
    RentalListAPIView, RentalDetailAPIView,
    RentalConfirmAPIView, RentalRejectAPIView, RentalStartAPIView, RentalCompleteAPIView,
    RentalCancelAPIView, RentalPayAPIView, RentalPaymentSyncAPIView, YooKassaWebhookAPIView,
    FeedbackViewSet,
    ChatListAPIView, ChatDetailAPIView, ChatMessageCreateAPIView, ChatMarkReadAPIView,
    ComplaintListAPIView, ComplaintDetailAPIView,
    PasswordResetRequestAPIView, PasswordResetConfirmAPIView, PasswordChangeAPIView,
    StatsAPIView, OwnerStatsAPIView,
    UserOperationsAPIView, AnalyticsAPIView,
    AdminUserListAPIView, AdminUserDetailAPIView,
    AdminAnalyticsAPIView, AdminOperationsAPIView, AdminAuditLogAPIView,
)

# Router для ViewSet (один класс — несколько эндпоинтов)
router = routers.DefaultRouter()
router.register(r'feedback', FeedbackViewSet, basename='feedbacks')

urlpatterns = [
    path('', include(router.urls)),

    # Авторизация
    path('register/', RegisterView.as_view(), name='register'),
    path('login/', CustomLoginView.as_view(), name='login'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),

    # Пользователи
    path('users/', UserProfileListAPIView.as_view(), name='users_list'),
    path('users/<int:pk>/', UserProfileDetailAPIView.as_view(), name='users_detail'),

    # Верификация email/телефона
    path('verification/send/', SendVerificationCodeAPIView.as_view(), name='send_verification'),
    path('verification/confirm/', ConfirmVerificationCodeAPIView.as_view(), name='confirm_verification'),

    # Автомобили
    path('car/', CarListAPIView.as_view(), name='car_list'),
    path('car/my/', CarOwnerListAPIView.as_view(), name='car_owner_list'),
    path('car/available/', CarAvailableAPIView.as_view(), name='car_available'),
    path('car/<int:pk>/', CarDetailAPIView.as_view(), name='car_detail'),
    path('car/<int:car_id>/unavailable/', CarUnavailableDateAPIView.as_view(), name='car_unavailable_dates'),
    path('car/unavailable/<int:pk>/', CarUnavailableDateDeleteAPIView.as_view(), name='car_unavailable_date_detail'),
    path('car/image/upload/', CarImageUploadAPIView.as_view(), name='car_image_upload'),
    path('car/image/bulk-upload/', CarImageBulkUploadAPIView.as_view(), name='car_image_bulk_upload'),
    path('car/image/<int:pk>/set-main/', CarImageSetMainAPIView.as_view(), name='car_image_set_main'),
    path('car/image/<int:pk>/', CarImageDeleteAPIView.as_view(), name='car_image_delete'),

    # Календарь доступности
    path('car/<int:pk>/calendar/', CarCalendarAPIView.as_view(), name='car_calendar'),

    # Избранное
    path('favorites/', FavoriteListAPIView.as_view(), name='favorites_list'),
    path('favorites/<int:pk>/', FavoriteDeleteAPIView.as_view(), name='favorites_delete'),

    # Аренда
    path('rental/', RentalListAPIView.as_view(), name='rental_list'),
    path('rental/<int:pk>/', RentalDetailAPIView.as_view(), name='rental_detail'),
    path('rental/<int:pk>/confirm/', RentalConfirmAPIView.as_view(), name='rental_confirm'),
    path('rental/<int:pk>/reject/', RentalRejectAPIView.as_view(), name='rental_reject'),
    path('rental/<int:pk>/start/', RentalStartAPIView.as_view(), name='rental_start'),
    path('rental/<int:pk>/complete/', RentalCompleteAPIView.as_view(), name='rental_complete'),
    # Отмена аренды с автоматическим возвратом платежа ЮKassa
    path('rental/<int:pk>/cancel/', RentalCancelAPIView.as_view(), name='rental_cancel'),
    # Оплата ЮKassa: создать платёж / вручную обновить статус
    path('rental/<int:pk>/pay/', RentalPayAPIView.as_view(), name='rental_pay'),
    path('rental/<int:pk>/payment/sync/', RentalPaymentSyncAPIView.as_view(), name='rental_payment_sync'),

    # Webhook ЮKassa (без авторизации, проверка через API ЮKassa)
    path('payments/yookassa/webhook/', YooKassaWebhookAPIView.as_view(), name='yookassa_webhook'),

    # Чат
    path('chat/', ChatListAPIView.as_view(), name='chat_list'),
    path('chat/<int:pk>/', ChatDetailAPIView.as_view(), name='chat_detail'),
    path('chat/<int:pk>/read/', ChatMarkReadAPIView.as_view(), name='chat_mark_read'),
    path('chat/message/', ChatMessageCreateAPIView.as_view(), name='chat_message_create'),

    # Жалобы
    path('complaints/', ComplaintListAPIView.as_view(), name='complaints_list'),
    path('complaints/<int:pk>/', ComplaintDetailAPIView.as_view(), name='complaints_detail'),

    # Сброс пароля
    path('password/reset/', PasswordResetRequestAPIView.as_view(), name='password_reset'),
    path('password/reset/confirm/', PasswordResetConfirmAPIView.as_view(), name='password_reset_confirm'),

    # Смена пароля авторизованного пользователя
    path('password/change/', PasswordChangeAPIView.as_view(), name='password_change'),

    # Статистика
    path('stats/', StatsAPIView.as_view(), name='stats'),
    path('owner/stats/', OwnerStatsAPIView.as_view(), name='owner_stats'),

    # Личный кабинет: журнал операций и аналитика
    path('operations/', UserOperationsAPIView.as_view(), name='operations'),
    path('analytics/', AnalyticsAPIView.as_view(), name='analytics'),

    # Админ-панель для фронтенда (только staff)
    path('admin/users/', AdminUserListAPIView.as_view(), name='admin_users_list'),
    path('admin/users/<int:pk>/', AdminUserDetailAPIView.as_view(), name='admin_users_detail'),
    path('admin/analytics/', AdminAnalyticsAPIView.as_view(), name='admin_analytics'),
    path('admin/operations/', AdminOperationsAPIView.as_view(), name='admin_operations'),
    path('admin/audit/', AdminAuditLogAPIView.as_view(), name='admin_audit'),
]
