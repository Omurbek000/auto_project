# Фоновые задачи Celery — отправка email и SMS вне HTTP-запроса.

from celery import shared_task

from .services import send_email, send_sms


@shared_task(name='project.send_email')
def send_email_task(subject, message, recipient_list):
    return send_email(subject, message, recipient_list)


@shared_task(name='project.send_sms')
def send_sms_task(phone_number, message):
    return send_sms(phone_number, message)
