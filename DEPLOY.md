# Деплой AVTO в production

Production-стек лежит в `docker-compose.prod.yml`: PostgreSQL, Redis, Gunicorn
(backend), Celery worker, Nginx (frontend + статика/media) и Caddy с
автоматическим HTTPS (Let's Encrypt).

Локальный `docker-compose.yml` не меняется — он для разработки на `localhost:8080`.

## Что нужно

- Linux-сервер с Docker и Docker Compose v2
- Домен, A/AAAA-запись которого указывает на IP сервера
- Открытые порты `80` и `443` (TCP; `443/udp` — для HTTP/3, опционально)
- Репозиторий склонирован на сервере

## Первый деплой

### 1. Конфигурация

```bash
cp .env.production.example .env.production
nano .env.production
```

Обязательно заполните:

- `DOMAIN` — ваш домен (например `avto.example.com`)
- `ACME_EMAIL` — email для Let's Encrypt
- `SECRET_KEY` — длинный случайный ключ:
  `python3 -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`
- `POSTGRES_PASSWORD` — надёжный пароль БД
- `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` — ваш домен
- `DJANGO_ADMIN_URL` — нестандартный путь админки (со слэшем в конце)
- `ENABLE_API_DOCS=False` — Swagger `/docs/` на проде закрыт
- `EMAIL_*` и `TWILIO_*` — если нужны реальные письма/SMS; без них
  уведомления уходят в лог контейнера
- `YOOKASSA_SHOP_ID`, `YOOKASSA_SECRET_KEY` — ключи магазина ЮKassa для
  онлайн-оплаты и автоматических возвратов; `YOOKASSA_RETURN_URL=https://<DOMAIN>/rentals`.
  Если ключи пустые, оплата выключена и аренда стартует без платежа

Проверьте конфиг перед запуском:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml config --quiet
```

### 2. Запуск

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml up -d --build
```

При старте backend автоматически выполнит `migrate` и `collectstatic`.
Caddy сам получит HTTPS-сертификат для `DOMAIN` (нужны DNS и порты 80/443).

Создайте суперпользователя:

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml exec backend \
  python manage.py createsuperuser
```

### 3. Проверка

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml ps
curl -fsS "https://<DOMAIN>/health/"         # {"status": "ok", "database": "ok"}
docker compose --env-file .env.production -f docker-compose.prod.yml logs -f backend worker caddy
```

Проверьте вручную:

- `https://<DOMAIN>/` — фронтенд
- `https://<DOMAIN>/<DJANGO_ADMIN_URL>` — Django-админка
- `https://<DOMAIN>/health/` — health-check (200 + JSON)
- `https://<DOMAIN>/docs/` — 404 (если `ENABLE_API_DOCS=False`)
- регистрация/логин/бронирование/чат
- оплата аренды (если настроена ЮKassa): подтверждённая аренда → «Оплатить» →
  страница ЮKassa → возврат на `/rentals` → статус «Оплачено» → «Начать аренду»
- возврат денег (если настроена ЮKassa): отмена оплаченной аренды → статус
  «Возврат в обработке» → webhook или «Проверить возврат» → «Возвращено»

## Онлайн-оплата ЮKassa

Код интеграции: `avto/project/payments.py`, настройки и инструкция —
в `avto/avto/settings.py` (блок «ЮKassa»), переменные — в `.env.production.example`.

1. В [личном кабинете ЮKassa](https://yookassa.ru/my) создайте магазин
   (для проверки — тестовый) и скопируйте **shopId** и **секретный ключ**
   из раздела «Настройки → Магазин». Секретный ключ храните только в
   `.env.production`, не коммитьте и не пересылайте в открытом виде.
2. Заполните в `.env.production`:
   ```
   YOOKASSA_SHOP_ID=123456
   YOOKASSA_SECRET_KEY=live_...   # или test_... для тестового магазина
   YOOKASSA_RETURN_URL=https://<DOMAIN>/rentals
   ```
   Перезапустите backend и worker:
   `docker compose --env-file .env.production -f docker-compose.prod.yml up -d`.
3. В кабинете ЮKassa включите HTTP-уведомления (webhook):
   `https://<DOMAIN>/payments/yookassa/webhook/`
   События: `payment.succeeded`, `payment.canceled`, `refund.succeeded`,
   `refund.canceled` (можно добавить `payment.waiting_for_capture` — статус
   всё равно перепроверяется через API).
4. Проверьте оплату на тестовом магазине: создайте и подтвердите аренду,
   нажмите «Оплатить», оплатите тестовой картой. После возврата на `/rentals`
   фронтенд автоматически запросит статус платежа (`POST /rental/<id>/payment/sync/`);
   также статус обновит webhook. Аренда станет доступна для старта («Начать аренду»).
5. Проверьте возврат: отмените оплаченную аренду кнопкой «Отменить» — возврат
   на полную сумму создаётся автоматически (`POST /rental/<id>/cancel/`).
   Статус обновит webhook или кнопка «Проверить возврат»; при ошибке API
   аренда останется подтверждённой, а возврат можно повторить.
6. Проверьте логи: `docker compose ... logs -f backend worker`. В журнале
   аудита админки будут записи `payment.created`, `payment.succeeded`,
   `payment.canceled`, `payment.failed`, а также `refund.created`,
   `refund.pending`, `refund.succeeded`, `refund.canceled`, `refund.failed`
   и `rental.canceled`.

Особенности и ограничения:
- Webhook не доверяет телу запроса: сервер заново запрашивает платёж или
  возврат через `GET /v3/payments/{id}` или `GET /v3/refunds/{id}`, сверяет
  id, сумму и валюту.
- Отмена оплаченной аренды оформляет полный возврат через `POST /v3/refunds`
  с `Idempotence-Key`; активный возврат переиспользуется, `failed`
  повторяется с тем же ключом, после `canceled` создаётся новая попытка.
  Незавершённый платёж отменяется через `POST /v3/payments/{id}/cancel` без возврата.
- Если ключи ЮKassa пустые, оплата и возвраты выключены (удобно для dev/CI).
- Локально без HTTPS-туннеля webhook недоступен; используйте кнопки
  «Проверить оплату» и «Проверить возврат» на странице «Мои аренды».

## Обновление после изменений

```bash
git pull
docker compose --env-file .env.production -f docker-compose.prod.yml up -d --build
```

Backend сам применит новые миграции и пересоберёт статику; worker
перезапустится с новым кодом. Volumes (`postgres_data`, `media_files`,
`static_files`, `caddy_data`) сохраняются.

## Логи и диагностика

```bash
docker compose --env-file .env.production -f docker-compose.prod.yml logs -f backend
docker compose --env-file .env.production -f docker-compose.prod.yml logs -f worker
docker compose --env-file .env.production -f docker-compose.prod.yml logs -f caddy
docker compose --env-file .env.production -f docker-compose.prod.yml exec backend \
  python manage.py check --deploy
```

## Бэкапы

Имена volumes фиксированы (`name: avto`): `avto_postgres_data`,
`avto_media_files`. Пример бэкапа в каталог `backups/`:

```bash
mkdir -p backups
# PostgreSQL
docker compose --env-file .env.production -f docker-compose.prod.yml exec -T db \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  | gzip > "backups/db-$(date +%F-%H%M).sql.gz"
# Media (загруженные фото машин/аватары)
docker run --rm -v avto_media_files:/media:ro -v "$PWD/backups:/backup" alpine \
  tar czf "/backup/media-$(date +%F).tar.gz" -C /media .
```

Восстановление:

```bash
gunzip -c backups/db-YYYY-MM-DD-HHMM.sql.gz | \
  docker compose --env-file .env.production -f docker-compose.prod.yml exec -T db \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
docker run --rm -v avto_media_files:/media -v "$PWD/backups:/backup" alpine \
  sh -c 'tar xzf /backup/media-YYYY-MM-DD.tar.gz -C /media'
```

Добавьте обе команды бэкапа в cron (например, ежедневно) и проверяйте
восстановление на тестовом окружении.

## Чек-лист безопасности перед запуском

- [ ] `DEBUG=False` (уже задан в `docker-compose.prod.yml`)
- [ ] Сгенерированы уникальные `SECRET_KEY` и `POSTGRES_PASSWORD`
- [ ] `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` = только ваш HTTPS-домен
- [ ] `ENABLE_API_DOCS=False` (Swagger закрыт)
- [ ] `DJANGO_ADMIN_URL` изменён со стандартного `admin/`
- [ ] Наружу открыты только `80` и `443` (PostgreSQL/Redis/backend не публикуются)
- [ ] Настроены SMTP и Twilio, иначе письма/SMS не доставляются
- [ ] Настроены ключи ЮKassa и webhook `https://<DOMAIN>/payments/yookassa/webhook/` с событиями платежей и возвратов (или оплата осознанно выключена)
- [ ] Настроены и проверены бэкапы БД и media
- [ ] `python manage.py check --deploy` без критичных предупреждений
- [ ] Caddy получил сертификат, HTTP редиректит на HTTPS
