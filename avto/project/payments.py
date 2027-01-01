# Интеграция онлайн-оплаты через ЮKassa (API v3).
#
# Как это работает:
# 1. Арендатор создаёт аренду (статус pending). Владелец подтверждает её
#    (статус confirmed). До оплаты аренду начать нельзя, если оплата включена.
# 2. Арендатор нажимает «Оплатить» → POST /rental/<id>/pay/.
#    Сервер создаёт запись Payment и платёж в ЮKassa через POST /v3/payments,
#    получает confirmation_url и возвращает его фронтенду. Фронтенд
#    перенаправляет пользователя на страницу оплаты ЮKassa.
# 3. После оплаты ЮKassa возвращает пользователя на YOOKASSA_RETURN_URL
#    (по умолчанию /rentals) и отправляет webhook на
#    /payments/yookassa/webhook/ с событием payment.succeeded или payment.canceled.
#    Webhook НЕ доверяет телу запроса: сервер заново запрашивает платёж через
#    GET /v3/payments/{id} с Basic-авторизацией и сверяет id, сумму и валюту.
# 4. Также статус можно обновить вручную: POST /rental/<id>/payment/sync/
#    (кнопка «Проверить оплату» на фронтенде) — полезно локально, где webhook
#    недоступен из интернета.
# 5. Когда Payment.status = succeeded, аренду можно начинать
#    (POST /rental/<id>/start/), а в списке аренд отображается «Оплачено».
# 6. При отмене оплаченной аренды (POST /rental/<id>/cancel/) сервер сам
#    создаёт возврат через POST /v3/refunds на полную сумму платежа.
#    Если платёж ещё не завершён, он отменяется через
#    POST /v3/payments/{id}/cancel без возврата денег. Возврат можно
#    перепроверить через POST /rental/<id>/payment/sync/ (GET /v3/refunds/{id}),
#    а webhook refund.succeeded / refund.canceled обновляет статус сам.
#
# Настройка (подробнее — в settings.py и DEPLOY.md):
#   YOOKASSA_SHOP_ID, YOOKASSA_SECRET_KEY — из личного кабинета ЮKassa;
#   если хотя бы один пуст, оплата выключена (payments_enabled() → False);
#   YOOKASSA_RETURN_URL — публичный URL страницы возврата после оплаты;
#   YOOKASSA_API_URL — по умолчанию https://api.yookassa.ru/v3.
#   В кабинете ЮKassa укажите webhook https://<DOMAIN>/payments/yookassa/webhook/.
#
# Безопасность:
# - секретный ключ используется только на сервере и никогда не уходит в ответы;
# - webhook не меняет статус по данным из тела запроса без перепроверки в API;
# - сумма и валюта сверяются с суммой аренды/платежа (защита от подмены);
# - статус succeeded не откатывается обратно (защита от запоздавших событий);
# - возврат привязан к успешному платежу этой же аренды, его сумма и валюта
#   сверяются с платежом, а Idempotence-Key защищает от двойного возврата;
# - все изменения платежа/возврата и ошибки пишутся в AuditLog/лог приложения.

import base64
import json
import logging
import uuid
from decimal import Decimal, InvalidOperation
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

from django.conf import settings
from django.utils import timezone

from .models import Payment, Refund
from .services import log_action

logger = logging.getLogger(__name__)

# Статусы, которые ЮKassa может вернуть в объекте платежа
REMOTE_STATUSES = ('pending', 'waiting_for_capture', 'succeeded', 'canceled')
# Статусы, которые ЮKassa может вернуть в объекте возврата
REFUND_REMOTE_STATUSES = ('pending', 'succeeded', 'canceled')


class YooKassaError(Exception):
    # Ошибка связи с ЮKassa или ошибка самого API (недоступность, 4xx/5xx)
    pass


class PaymentsNotConfiguredError(YooKassaError):
    # Онлайн-оплата выключена: не заданы ключи магазина
    pass


class PaymentPayloadError(Exception):
    # Ответ ЮKassa не прошёл проверку (нет id, неверная сумма/валюта и т.п.)
    pass


def payments_enabled():
    # Онлайн-оплата включена только когда заданы оба ключа магазина
    shop_id = getattr(settings, 'YOOKASSA_SHOP_ID', '') or ''
    secret_key = getattr(settings, 'YOOKASSA_SECRET_KEY', '') or ''
    return bool(shop_id.strip() and secret_key.strip())


def _auth_header():
    # Basic-авторизация ЮKassa: base64(shopId:secretKey)
    shop_id = settings.YOOKASSA_SHOP_ID.strip()
    secret_key = settings.YOOKASSA_SECRET_KEY.strip()
    token = base64.b64encode(f'{shop_id}:{secret_key}'.encode('utf-8')).decode('ascii')
    return f'Basic {token}'


def _request_yookassa(method, path, payload=None, idempotence_key=None):
    # Единая точка HTTP-запросов к API ЮKassa через стандартную библиотеку.
    # Возвращает распарсенный JSON или выбрасывает YooKassaError.
    if not payments_enabled():
        raise PaymentsNotConfiguredError(
            'Онлайн-оплата не настроена: заполните YOOKASSA_SHOP_ID и YOOKASSA_SECRET_KEY в .env'
        )

    base_url = getattr(settings, 'YOOKASSA_API_URL', 'https://api.yookassa.ru/v3').rstrip('/')
    url = f'{base_url}/{path.lstrip("/")}'
    data = None
    headers = {
        'Authorization': _auth_header(),
        'Accept': 'application/json',
    }
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    if idempotence_key:
        # Idempotence-Key обязателен для POST /payments и защищает от дублей
        headers['Idempotence-Key'] = str(idempotence_key)

    req = urlrequest.Request(url, data=data, headers=headers, method=method)
    timeout = getattr(settings, 'YOOKASSA_TIMEOUT', 15)

    try:
        with urlrequest.urlopen(req, timeout=timeout) as response:
            body = response.read().decode('utf-8')
    except urlerror.HTTPError as exc:
        # ЮKassa вернула ошибку: пытаемся достать описание из JSON-тела
        detail = ''
        try:
            error_body = json.loads(exc.read().decode('utf-8'))
            detail = error_body.get('description') or error_body.get('code') or ''
        except Exception:
            detail = ''
        message = f'ЮKassa вернула ошибку {exc.code}: {detail or exc.reason}'
        logger.warning(message)
        raise YooKassaError(message) from exc
    except (urlerror.URLError, TimeoutError, OSError) as exc:
        # Нет сети, DNS, таймаут и т.п. — не раскрываем пользователю детали ключей
        message = f'Не удалось связаться с ЮKassa: {exc}'
        logger.warning(message)
        raise YooKassaError(message) from exc

    try:
        return json.loads(body)
    except (ValueError, TypeError) as exc:
        raise YooKassaError('ЮKassa вернула некорректный ответ') from exc


def create_yookassa_payment(payment):
    # Создаёт платёж в ЮKassa для локальной записи Payment.
    # Возвращает объект платежа из ответа API (dict).
    # Параметры:
    #   capture=True — деньги списываются сразу (одностадийная оплата);
    #   confirmation.type='redirect' — перенаправление на страницу ЮKassa;
    #   idempotence_key — уникальный ключ из Payment, повторный запрос не создаст дубль.
    rental = payment.rental
    # Возвращаем пользователя на страницу аренд с метками, по которым фронтенд
    # сам запустит проверку статуса (нужно локально, где webhook недоступен).
    base_return_url = getattr(settings, 'YOOKASSA_RETURN_URL', '') or 'http://localhost:5173/rentals'
    separator = '&' if '?' in base_return_url else '?'
    return_url = f'{base_return_url}{separator}payment=return&rental_id={rental.id}'
    payload = {
        'amount': {
            'value': format(payment.amount, '.2f'),
            'currency': payment.currency,
        },
        'capture': True,
        'confirmation': {
            'type': 'redirect',
            'return_url': return_url,
        },
        'description': f'Аренда автомобиля №{rental.id}: {rental.car.brand} {rental.car.model_name}',
        'metadata': {
            'rental_id': str(rental.id),
            'payment_id': str(payment.id),
        },
    }
    return _request_yookassa(
        'POST', 'payments', payload=payload, idempotence_key=payment.idempotence_key
    )


def fetch_yookassa_payment(yookassa_payment_id):
    # Запрашивает актуальный статус платежа в ЮKassa по его ID.
    safe_id = urlparse.quote(str(yookassa_payment_id), safe='')
    return _request_yookassa('GET', f'payments/{safe_id}')


def _parse_remote_amount(data, subject='платежа'):
    # Достаёт сумму и валюту из объекта платежа или возврата ЮKassa
    amount = data.get('amount')
    if not isinstance(amount, dict):
        raise PaymentPayloadError(f'В ответе ЮKassa нет суммы {subject}')
    try:
        value = Decimal(str(amount.get('value')))
    except (InvalidOperation, TypeError, ValueError):
        raise PaymentPayloadError(f'Некорректная сумма {subject} в ответе ЮKassa')
    currency = amount.get('currency')
    if not currency:
        raise PaymentPayloadError(f'В ответе ЮKassa нет валюты {subject}')
    return value, str(currency)


def apply_remote_payment_data(payment, data):
    # Применяет проверенный объект платежа ЮKassa к локальной записи Payment.
    # Возвращает True, если запись изменилась.
    # Используется и при создании платежа, и при sync, и в webhook — поэтому
    # все проверки собраны в одном месте.
    if not isinstance(data, dict):
        raise PaymentPayloadError('Ответ ЮKassa не является объектом')
    remote_id = data.get('id')
    if not remote_id:
        raise PaymentPayloadError('В ответе ЮKassa нет id платежа')
    remote_id = str(remote_id)

    # Защита от подмены: локальный платёж можно связать только с одним ID ЮKassa
    if payment.yookassa_payment_id and payment.yookassa_payment_id != remote_id:
        raise PaymentPayloadError('ID платежа ЮKassa не совпадает с сохранённым')

    status_value = data.get('status')
    if status_value not in REMOTE_STATUSES:
        raise PaymentPayloadError(f'Неизвестный статус платежа ЮKassa: {status_value}')

    remote_amount, remote_currency = _parse_remote_amount(data)
    if remote_amount != payment.amount:
        raise PaymentPayloadError('Сумма платежа ЮKassa не совпадает с суммой аренды')
    if remote_currency != payment.currency:
        raise PaymentPayloadError('Валюта платежа ЮKassa не совпадает с валютой аренды')

    old_status = payment.status
    changed = False

    if payment.yookassa_payment_id != remote_id:
        payment.yookassa_payment_id = remote_id
        changed = True

    # Успешный платёж — финальный: запоздавшие canceled/pending не откатывают его
    if old_status == 'succeeded' and status_value != 'succeeded':
        if changed:
            payment.save(update_fields=['yookassa_payment_id', 'updated_date'])
        logger.warning(
            'Игнорируем статус %s для уже успешного платежа #%s', status_value, payment.id
        )
        return changed

    if payment.status != status_value:
        payment.status = status_value
        changed = True

    confirmation = data.get('confirmation')
    confirmation_url = confirmation.get('confirmation_url') if isinstance(confirmation, dict) else None
    if confirmation_url and payment.confirmation_url != confirmation_url:
        payment.confirmation_url = confirmation_url
        changed = True

    if status_value == 'succeeded' and payment.paid_at is None:
        payment.paid_at = timezone.now()
        changed = True

    if status_value == 'canceled':
        details = data.get('cancellation_details')
        reason = details.get('reason') if isinstance(details, dict) else None
        if reason and payment.error_message != str(reason):
            payment.error_message = str(reason)
            changed = True

    if not changed:
        return False

    payment.save()

    # Пишем в журнал аудита только значимые переходы статусов
    if old_status != payment.status:
        log_action(
            None,
            f'payment.{payment.status}',
            payment,
            {
                'rental_id': payment.rental_id,
                'yookassa_payment_id': payment.yookassa_payment_id,
                'amount': str(payment.amount),
            },
        )
    return True


def sync_payment_from_yookassa(payment):
    # Перепроверяет платёж через API ЮKassa и обновляет локальный статус.
    # Используется и в sync-эндпоинте, и в webhook (не доверяем телу webhook).
    if not payment.yookassa_payment_id:
        raise PaymentPayloadError('У платежа ещё нет ID ЮKassa')
    data = fetch_yookassa_payment(payment.yookassa_payment_id)
    return apply_remote_payment_data(payment, data)


def cancel_yookassa_payment(yookassa_payment_id):
    # Отменяет незавершённый платёж в ЮKassa (POST /v3/payments/{id}/cancel).
    # Возвращает обновлённый объект платежа; деньги при этом не списываются.
    safe_id = urlparse.quote(str(yookassa_payment_id), safe='')
    return _request_yookassa(
        'POST', f'payments/{safe_id}/cancel', idempotence_key=uuid.uuid4()
    )


def create_yookassa_refund(refund):
    # Создаёт возврат в ЮKassa на полную сумму платежа.
    # Idempotence-Key берётся из Refund: повторный запрос с тем же ключом
    # не создаст второй возврат, а вернёт уже созданный.
    payment = refund.payment
    if not payment.yookassa_payment_id:
        raise PaymentPayloadError('У платежа нет ID ЮKassa')
    rental = payment.rental
    payload = {
        'payment_id': payment.yookassa_payment_id,
        'amount': {
            'value': format(refund.amount, '.2f'),
            'currency': refund.currency,
        },
        'description': (
            f'Возврат по аренде автомобиля №{rental.id}: '
            f'{rental.car.brand} {rental.car.model_name}'
        ),
    }
    return _request_yookassa(
        'POST', 'refunds', payload=payload, idempotence_key=refund.idempotence_key
    )


def fetch_yookassa_refund(yookassa_refund_id):
    # Запрашивает актуальный статус возврата в ЮKassa по его ID.
    safe_id = urlparse.quote(str(yookassa_refund_id), safe='')
    return _request_yookassa('GET', f'refunds/{safe_id}')


def apply_remote_refund_data(refund, data):
    # Применяет проверенный объект возврата ЮKassa к локальной записи Refund.
    # Возвращает True, если запись изменилась.
    if not isinstance(data, dict):
        raise PaymentPayloadError('Ответ ЮKassa не является объектом')
    remote_id = data.get('id')
    if not remote_id:
        raise PaymentPayloadError('В ответе ЮKassa нет id возврата')
    remote_id = str(remote_id)

    if refund.yookassa_refund_id and refund.yookassa_refund_id != remote_id:
        raise PaymentPayloadError('ID возврата ЮKassa не совпадает с сохранённым')

    payment = refund.payment
    remote_payment_id = data.get('payment_id')
    if not remote_payment_id:
        raise PaymentPayloadError('В ответе ЮKassa нет ID платежа для возврата')
    if payment.yookassa_payment_id and str(remote_payment_id) != payment.yookassa_payment_id:
        raise PaymentPayloadError('ID платежа в возврате не совпадает с сохранённым')

    status_value = data.get('status')
    if status_value not in REFUND_REMOTE_STATUSES:
        raise PaymentPayloadError(f'Неизвестный статус возврата ЮKassa: {status_value}')

    remote_amount, remote_currency = _parse_remote_amount(data, subject='возврата')
    if remote_amount != refund.amount:
        raise PaymentPayloadError('Сумма возврата ЮKassa не совпадает с суммой платежа')
    if remote_currency != refund.currency:
        raise PaymentPayloadError('Валюта возврата ЮKassa не совпадает с валютой платежа')

    old_status = refund.status
    changed = False

    if refund.yookassa_refund_id != remote_id:
        refund.yookassa_refund_id = remote_id
        changed = True

    # Успешный возврат — финальный: запоздавшие pending/canceled его не откатывают
    if old_status == 'succeeded' and status_value != 'succeeded':
        if changed:
            refund.save(update_fields=['yookassa_refund_id', 'updated_date'])
        logger.warning(
            'Игнорируем статус %s для уже успешного возврата #%s', status_value, refund.id
        )
        return changed

    if refund.status != status_value:
        refund.status = status_value
        changed = True

    if status_value in ('pending', 'succeeded') and refund.error_message:
        refund.error_message = ''
        changed = True

    if status_value == 'succeeded' and refund.refunded_at is None:
        refund.refunded_at = timezone.now()
        changed = True

    if status_value == 'canceled':
        details = data.get('cancellation_details')
        reason = details.get('reason') if isinstance(details, dict) else None
        if reason and refund.error_message != str(reason):
            refund.error_message = str(reason)
            changed = True

    if not changed:
        return False

    refund.save()

    if old_status != refund.status:
        log_action(
            None,
            f'refund.{refund.status}',
            refund,
            {
                'rental_id': payment.rental_id,
                'payment_id': payment.id,
                'yookassa_refund_id': refund.yookassa_refund_id,
                'amount': str(refund.amount),
            },
        )
    return True


def sync_refund_from_yookassa(refund):
    # Перепроверяет возврат через API ЮKassa и обновляет локальный статус.
    if not refund.yookassa_refund_id:
        raise PaymentPayloadError('У возврата ещё нет ID ЮKassa')
    data = fetch_yookassa_refund(refund.yookassa_refund_id)
    return apply_remote_refund_data(refund, data)


def request_rental_refund(rental):
    # Создаёт (или повторяет) возврат по успешному платежу аренды.
    # Возвращает Refund с актуальным статусом. Если возврат уже pending/succeeded,
    # повторно в ЮKassa не отправляет. Локальную ошибку (failed) повторяет
    # с тем же Idempotence-Key, чтобы ЮKassa не создала второй возврат.
    payment = rental.paid_payment
    if not payment:
        raise PaymentPayloadError('У аренды нет успешного платежа')

    active_refund = payment.refunds.filter(
        status__in=('pending', 'succeeded')
    ).order_by('-created_date', '-id').first()
    if active_refund:
        return active_refund

    if not payment.yookassa_payment_id:
        raise PaymentPayloadError('У платежа нет ID ЮKassa')

    latest = payment.refunds.order_by('-created_date', '-id').first()
    if latest and latest.status == 'failed':
        refund = latest
    else:
        refund = Refund.objects.create(
            payment=payment,
            amount=payment.amount,
            currency=payment.currency,
        )
        log_action(
            None,
            'refund.created',
            refund,
            {
                'rental_id': rental.id,
                'payment_id': payment.id,
                'amount': str(refund.amount),
            },
        )

    try:
        data = create_yookassa_refund(refund)
        apply_remote_refund_data(refund, data)
    except (YooKassaError, PaymentPayloadError) as exc:
        refund.status = 'failed'
        refund.error_message = str(exc)
        refund.save(update_fields=['status', 'error_message', 'updated_date'])
        log_action(
            None,
            'refund.failed',
            refund,
            {
                'rental_id': rental.id,
                'payment_id': payment.id,
                'error': str(exc),
            },
        )
        raise
    return refund


def sync_or_cancel_payment_for_rental(rental):
    # Готовит неоплаченную аренду к отмене: перепроверяет последний платёж
    # в ЮKassa и отменяет его, если он ещё не завершён.
    # Возвращает Payment, если платёж неожиданно оказался успешным
    # (тогда вызывающий код должен оформить возврат), иначе None.
    payment = rental.latest_payment
    if not payment:
        return None
    if payment.status == 'succeeded':
        return payment
    if not payment.yookassa_payment_id:
        if payment.status in ('pending', 'waiting_for_capture'):
            payment.status = 'canceled'
            payment.error_message = 'Отменено до создания платежа в ЮKassa'
            payment.save(update_fields=['status', 'error_message', 'updated_date'])
            log_action(None, 'payment.canceled', payment, {'rental_id': rental.id})
        return None
    if payment.status == 'canceled':
        return None

    if not payments_enabled():
        raise PaymentsNotConfiguredError(
            'Онлайн-оплата не настроена: заполните YOOKASSA_SHOP_ID и YOOKASSA_SECRET_KEY в .env'
        )

    # Сначала узнаём актуальный статус: пользователь мог успеть оплатить
    # по старой ссылке, пока webhook ещё не пришёл.
    data = fetch_yookassa_payment(payment.yookassa_payment_id)
    apply_remote_payment_data(payment, data)
    if payment.status == 'succeeded':
        return payment

    if payment.status in ('pending', 'waiting_for_capture'):
        data = cancel_yookassa_payment(payment.yookassa_payment_id)
        apply_remote_payment_data(payment, data)
        if payment.status == 'succeeded':
            return payment
        if payment.status != 'canceled':
            raise PaymentPayloadError(
                f'Не удалось отменить платёж: статус в ЮKassa — {payment.status}'
            )
    return None
