# Вспомогательные сервисы — отправка email и SMS
# В dev-режиме выводят в консоль. В production отправляют по-настоящему

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
import logging
import threading

logger = logging.getLogger(__name__)


# Отправка email. Если SMTP не настроен — выводит в консоль
def send_email(subject, message, recipient_list):
    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipient_list,
            fail_silently=False,
        )
        return True
    except Exception as e:
        logger.warning(f'[EMAIL] Ошибка отправки на {recipient_list}: {e}')
        print(f'[EMAIL] To: {recipient_list} | Subject: {subject} | Message: {message}')
        return False


# Запуск функции в фоновом потоке — чтобы письма и SMS не тормозили HTTP-запрос.
def run_in_background(func, *args, **kwargs):
    threading.Thread(target=func, args=args, kwargs=kwargs, daemon=True).start()


# Если настроен брокер Celery — ставим задачу в очередь, иначе запускаем поток.
# При ошибке брокера не теряем уведомление и откатываемся на фоновый поток.
def dispatch_email(subject, message, recipient_list):
    if getattr(settings, 'CELERY_BROKER_URL', ''):
        try:
            from .tasks import send_email_task
            send_email_task.delay(subject, message, recipient_list)
            return
        except Exception as e:
            logger.warning(f'[CELERY] Не удалось поставить email в очередь: {e}')
    run_in_background(send_email, subject, message, recipient_list)


def dispatch_sms(phone_number, message):
    if getattr(settings, 'CELERY_BROKER_URL', ''):
        try:
            from .tasks import send_sms_task
            send_sms_task.delay(phone_number, message)
            return
        except Exception as e:
            logger.warning(f'[CELERY] Не удалось поставить SMS в очередь: {e}')
    run_in_background(send_sms, phone_number, message)


# Уведомления отправляем только после успешного коммита транзакции и в фоне.
def send_email_in_background(subject, message, recipient_list):
    transaction.on_commit(
        lambda: dispatch_email(subject, message, recipient_list)
    )


def send_sms_in_background(phone_number, message):
    transaction.on_commit(
        lambda: dispatch_sms(phone_number, message)
    )


# Запись действия в журнал аудита (AuditLog).
# Вызывается из views при важных событиях: регистрация, блокировка/верификация
# пользователя, смена ролей, изменение статуса жалобы, ответ админа.
# Аргументы:
#   user    — кто совершил действие (может быть None)
#   action  — строковый код действия, например 'user.blocked'
#   obj     — объект, над которым совершено действие (необязательно)
#   details — словарь с доп. информацией (например {'from': 'pending', 'to': 'resolved'})
def log_action(user, action, obj=None, details=None):
    from .models import AuditLog  # локальный импорт — чтобы не было циклической зависимости

    return AuditLog.objects.create(
        user=user,
        action=action,
        model_name=obj.__class__.__name__ if obj else '',
        object_id=obj.pk if obj else None,
        details=details or {},
    )


# Отправка SMS. Если Twilio не настроен — выводит в консоль
def send_sms(phone_number, message):
    if not phone_number:
        print(f'[SMS] Нет номера телефона. Сообщение: {message}')
        return False

    twilio_sid = getattr(settings, 'TWILIO_ACCOUNT_SID', None)
    twilio_token = getattr(settings, 'TWILIO_AUTH_TOKEN', None)
    twilio_phone = getattr(settings, 'TWILIO_PHONE_NUMBER', None)

    if twilio_sid and twilio_token and twilio_phone:
        try:
            from twilio.rest import Client
            client = Client(twilio_sid, twilio_token)
            client.messages.create(
                body=message,
                from_=twilio_phone,
                to=phone_number
            )
            return True
        except Exception as e:
            logger.warning(f'[SMS] Twilio ошибка: {e}')

    # Если Twilio не настроен — выводим в консоль
    print(f'[SMS] To: {phone_number} | Message: {message}')
    return False
