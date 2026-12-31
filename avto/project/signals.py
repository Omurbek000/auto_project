# Сигналы (signals) — «слушатели» событий в Django.
# Когда происходит событие (например, сохранение аренды), Django автоматически
# вызывает эти функции. Здесь мы используем это для двух вещей:
#   1) Автоматически менять доступность машины (is_available) при изменении статуса аренды
#   2) Рассылать уведомления (email + SMS) владельцу и арендатору
#
# Важно: сигналы вызываются и из админки, и из API, поэтому проверки
# статусов дублируют логику views — это сделано намеренно.
# Уведомления уходят в фоне и только после коммита транзакции (см. services.py).

import logging

from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import Rental, ChatMessage, Chat, Car
from .services import send_email_in_background, send_sms_in_background

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Rental)
def update_car_availability_on_rental_create(sender, instance, created, **kwargs):
    # Срабатывает ПОСЛЕ создания новой аренды.
    # Задачи: пометить машину недоступной, создать чат для переговоров,
    # уведомить владельца о новой заявке (email + SMS).
    if created and instance.status in ['pending', 'confirmed', 'active']:
        # Пока аренда висит (pending/confirmed/active) — машина занята
        instance.car.is_available = False
        instance.car.save()

        # Чат создаётся автоматически вместе с арендой — сторонам есть где общаться
        Chat.objects.get_or_create(rental=instance)

        # Письмо владельцу о новой заявке на аренду
        if instance.status == 'pending':
            owner = instance.car.owner
            send_email_in_background(
                f'Новый запрос на аренду {instance.car.brand} {instance.car.model_name}',
                f'Пользователь {instance.renter.username} хочет арендовать ваш автомобиль с {instance.start_date} по {instance.end_date}.',
                [owner.email],
            )

            # SMS-уведомление владельцу (если Twilio настроен — реальное, иначе в консоль)
            send_sms_in_background(
                owner.phone_number,
                f'Новый запрос на аренду {instance.car.brand} {instance.car.model_name} от {instance.renter.username}'
            )


@receiver(pre_save, sender=Rental)
def update_car_availability_on_rental_status_change(sender, instance, **kwargs):
    # Срабатывает ПЕРЕД сохранением изменения существующей аренды.
    # Сравниваем старый статус (из БД) с новым и:
    #   - завершена/отменена аренда  → машина снова доступна (если нет других активных аренд)
    #   - аренда «оживилась»         → машина снова занята
    #   - pending → confirmed        → письмо и SMS арендатору об подтверждении
    #   - pending → canceled         → письмо и SMS арендатору об отклонении
    if not instance.pk:
        return

    try:
        # Достаём «старую» версию записи, чтобы понять, что именно изменилось
        old_instance = Rental.objects.get(pk=instance.pk)

        # Изменение доступности машины в зависимости от смены статуса
        if old_instance.status in ['pending', 'confirmed', 'active'] and instance.status in ['completed', 'canceled']:
            has_other_rentals = Rental.objects.filter(
                car_id=instance.car_id,
                status__in=['pending', 'confirmed', 'active']
            ).exclude(pk=instance.pk).exists()
            instance.car.is_available = not has_other_rentals
            instance.car.save()
        elif old_instance.status in ['completed', 'canceled'] and instance.status in ['pending', 'confirmed', 'active']:
            instance.car.is_available = False
            instance.car.save()

        # Владелец подтвердил заявку — сообщаем арендатору
        if old_instance.status == 'pending' and instance.status == 'confirmed':
            send_email_in_background(
                'Ваша аренда подтверждена!',
                f'Владелец подтвердил вашу аренду {instance.car.brand} {instance.car.model_name} с {instance.start_date} по {instance.end_date}.',
                [instance.renter.email],
            )
            send_sms_in_background(
                instance.renter.phone_number,
                f'Ваша аренда {instance.car.brand} {instance.car.model_name} подтверждена!'
            )

        # Владелец отклонил заявку — сообщаем арендатору
        if old_instance.status == 'pending' and instance.status == 'canceled':
            send_email_in_background(
                'Ваша аренда отклонена',
                f'К сожалению, владелец отклонил вашу аренду {instance.car.brand} {instance.car.model_name}.',
                [instance.renter.email],
            )
            send_sms_in_background(
                instance.renter.phone_number,
                f'Ваша аренда {instance.car.brand} {instance.car.model_name} отклонена владельцем'
            )

    except Rental.DoesNotExist:
        # Бывает при конкурентных сохранениях — просто логируем и пропускаем
        logger.warning('Rental.DoesNotExist в pre_save сигнале для pk=%s', instance.pk)


@receiver(post_delete, sender=Rental)
def update_car_availability_on_rental_delete(sender, instance, **kwargs):
    # При удалении аренды пересчитываем доступность машины: если других
    # активных/ожидающих аренд нет — машина снова доступна.
    has_other_rentals = Rental.objects.filter(
        car_id=instance.car_id,
        status__in=['pending', 'confirmed', 'active']
    ).exists()
    # update() вместо save() — машина может удаляться каскадом вместе с арендой
    Car.objects.filter(pk=instance.car_id).update(is_available=not has_other_rentals)


@receiver(post_save, sender=ChatMessage)
def send_notification_on_new_message(sender, instance, created, **kwargs):
    # Уведомляем собеседника о новом сообщении в чате.
    # Получатель — противоположная сторона аренды:
    # если писал арендатор → уведомляем владельца, и наоборот.
    if not created:
        return

    rental = instance.chat.rental
    # Определяем, кому адресовано уведомление (тот, кто НЕ отправитель)
    recipient = rental.car.owner if instance.sender == rental.renter else rental.renter

    # Письмо получателю (текст сообщения обрезаем до 50 символов для SMS)
    send_email_in_background(
        f'Новое сообщение от {instance.sender.username}',
        f'{instance.sender.username}: {instance.message}',
        [recipient.email],
    )
    send_sms_in_background(
        recipient.phone_number,
        f'Новое сообщение от {instance.sender.username}: {instance.message[:50]}'
    )
