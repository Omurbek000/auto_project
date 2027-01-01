<div align="center">

# 🚗 AVTO · Car Rental Platform

### Маркетплейс аренды автомобилей

<p>
  <img src="https://img.shields.io/badge/Django-5.2-092E20?style=for-the-badge&logo=django&logoColor=white"/>
  <img src="https://img.shields.io/badge/DRF-3.15-FF1709?style=for-the-badge&logo=django&logoColor=white"/>
  <img src="https://img.shields.io/badge/React-19-61DAFB?style=for-the-badge&logo=react&logoColor=black"/>
  <img src="https://img.shields.io/badge/TypeScript-6-3178C6?style=for-the-badge&logo=typescript&logoColor=white"/>
  <img src="https://img.shields.io/badge/Vite-8-646CFF?style=for-the-badge&logo=vite&logoColor=white"/>
  <img src="https://img.shields.io/badge/TanStack_Query-5-FF4154?style=for-the-badge&logo=react-query&logoColor=white"/>
</p>

<p>
  <img src="https://img.shields.io/badge/status-production_ready-10B981?style=flat-square"/>
  <img src="https://img.shields.io/badge/tests-268_passing-10B981?style=flat-square"/>
  <img src="https://img.shields.io/badge/endpoints-60+-4F8CFF?style=flat-square"/>
  <img src="https://img.shields.io/badge/pages-16-4F8CFF?style=flat-square"/>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white"/>
</p>

**От каталога до отзыва — полный цикл за 4 клика**

`Каталог → Календарь → Бронь → Чат → Отзывы → Дашборд`

[🎬 Презентация](presentation_menu.html) • [📖 Swagger](http://127.0.0.1:8000/docs/) • [🛠️ Админка](http://127.0.0.1:8000/admin/)

</div>

---

## ✨ Что внутри

```mermaid
flowchart LR
    A[🔍 Каталог<br/>поиск + фильтры] --> B[📅 Календарь<br/>свободно/занято]
    B --> C[📸 Фото<br/>is_main]
    C --> D[🔄 Бронь<br/>pending→confirmed]
    D --> E[✅ Active<br/>защита гонки]
    E --> F[💬 Чат<br/>по аренде]
    F --> G[⭐ Отзывы<br/>только участники]
    G --> H[📊 Дашборд<br/>KPI + CSV]
    style A fill:#7c3aed,stroke:#fff,color:#fff
    style D fill:#f59e0b,stroke:#fff,color:#fff
    style H fill:#111827,stroke:#fff,color:#fff
```

| | Возможность | Как |
|---|---|---|
| 🔍 | **Каталог** | `debounce` поиск, `django-filter` (город, топливо, КПП, цена, даты), пагинация `StandardPagination` |
| 🖼️ | **Лайтбокс** | `← →`, `ESC`, счётчик, как на маркетплейсах |
| 📸 | **Фото** | Пакет `multipart`, `is_main`, `signals` |
| 📅 | **Календарь** | `dayjs`, автоподсчёт цены `price_per_day * дней` |
| 🔄 | **Бронь** | `pending → confirmed → active → completed`, `select_for_update` против двойной брони |
| 💳 | **Оплата и возврат** | ЮKassa API v3: `Payment`/`Refund`, ссылка на оплату, автоматический полный возврат при отмене оплаченной аренды, webhook с перепроверкой через API, ручной sync; без ключей оплата выключена |
| 💬 | **Чат** | `ChatMessage` по `rental`, `is_read`, `TanStack Query` polling |
| ⭐ | **Отзывы** | `Feedback` только после `completed`, `unique_together` |
| 👥 | **Роли** | `renter` / `owner` (`is_owner`) / `admin` (`is_staff`) |
| 📊 | **Дашборд** | `recharts` KPI, `CSV` экспорт, `AuditLog` read-only |

---

## 🧱 Стек

### 🐍 Бекенд `avto/`

| | Технология | Зачем | Где |
|---|---:|---|---|
| 🐍 | **Python 3.12 + Django 5.2** | Модели, `signals`, `admin` | `avto/project/models.py` |
| 🧩 | **DRF 3.15** | `ModelSerializer`, `ViewSet`, `permissions` | `serializers.py:10` |
| 🔐 | **SimpleJWT** | `access 5ч + refresh 30дн`, `blacklist` | `views.py:Login` |
| 🗄️ | **SQLite / PostgreSQL** | SQLite в dev, PostgreSQL по `POSTGRES_DB` | `settings.py:DATABASES` |
| 🔎 | **django-filter** | `CarFilter`, `RentalFilter` | `filters.py:8` |
| 📖 | **drf-yasg** | Swagger `/docs/` | `urls.py:docs` |
| 📧 | **SMTP/Twilio** | Email/SMS в консоль dev | `services.py` |
| 📨 | **Celery + Redis** | Очередь email/SMS, worker в Docker Compose | `avto/celery.py`, `project/tasks.py` |
| 💳 | **ЮKassa API v3** | Онлайн-оплата и автоматические возвраты (stdlib `urllib`, без SDK), webhook + sync | `project/payments.py`, `Payment`, `Refund` |
| 🌐 | **CORS** | `Vite :5173` | `settings.py:CORS_ALLOWED_ORIGINS` |

### ⚛️ Фронтенд `frontend/`

| | Технология | Зачем |
|---|---:|---|
| ⚛️ | **React 19 + Vite 8** | HMR, `5173`, `React.lazy` для страниц |
| 🔷 | **TypeScript 6** | `types/api.ts` все модели |
| 🗂️ | **TanStack Query 5** | `useQuery`/`useMutation`, кэш |
| 🧭 | **React Router 7** | `RequireAuth` |
| 📋 | **react-hook-form + zod** | `zodResolver` |
| 🔌 | **axios** | `Bearer` + авто-refresh `401` |
| 🎨 | **lucide-react** | Иконки |
| 📊 | **recharts** | `BarChart`, `LineChart` |
| 📅 | **dayjs** | Календарь |

---

## 📦 Структура

```
auto_project/
├── 🐍 avto/
│   ├── avto/                 # settings, urls, wsgi, celery, views (health)
│   └── project/
│       ├── models.py         # User, Car, Rental, Payment, Refund, CarImage, Feedback, ChatMessage, AuditLog
│       ├── views.py          # 60+ endpoints (ViewSet + generics)
│       ├── serializers.py    # validate_dates, PrimaryKeyRelatedField
│       ├── permissions.py    # IsOwner, IsRenter
│       ├── signals.py        # post_save → Car.is_available
│       ├── services.py       # фоновые email/SMS (Celery или поток), Audit
│       ├── payments.py       # ЮKassa API v3: платежи, возвраты, отмена, sync, webhook
│       ├── tasks.py          # Celery-задачи project.send_email/send_sms
│       ├── filters.py        # CarFilter (price, fuel, city)
│       ├── pagination.py     # PageNumberPagination 10
│       └── tests.py          # 268 tests
├── ⚛️ frontend/src/
│   ├── api/client.ts         # API_URL, interceptors, refresh
│   ├── types/api.ts          # Car, Rental, User
│   ├── pages/ (16)           # Catalog, CarDetail, Calendar, Chat, Dashboard
│   ├── components/           # CarCard, Calendar, Charts, ui/*
│   ├── features/auth/        # AuthContext
│   └── index.css             # glassmorphism
├── 🎬 presentation*.html     # меню · бек · фронт
├── 🐳 Dockerfile / docker-compose.yml / docker-compose.prod.yml
├── 🔐 Caddyfile · .env.production.example · DEPLOY.md
├── ⚙️ .github/workflows/ci.yml
└── requirements.txt
```

---

## 🚀 Быстрый старт — 5 минут

> **Клонируешь → ставишь → запускаешь 2 терминала. Всё на `localhost`.**

<details>
<summary><b>1️⃣ Клонировать</b></summary>

```powershell
git clone https://github.com/Omurbek000/auto_project.git
cd auto_project
git status
```

</details>

<details>
<summary><b>2️⃣ Бекенд — venv + зависимости</b></summary>

```powershell
py -3.12 -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate    # Mac/Linux

pip install --upgrade pip
pip install -r requirements.txt
copy .env.example .env         # Windows
# cp .env.example .env        # Mac

# .env уже готов: SECRET_KEY, DB SQLite, CORS http://localhost:5173
notepad .env
```

</details>

<details>
<summary><b>3️⃣ Миграции + суперюзер</b></summary>

```powershell
cd avto
python manage.py migrate
python manage.py createsuperuser  # admin / admin@example.com
python manage.py shell -c "from project.models import User; print(User.objects.count())"
cd ..
```

</details>

<details>
<summary><b>4️⃣ Запустить — 2 терминала</b></summary>

```powershell
# Терминал 1 — Django
cd avto
python manage.py runserver
# → http://127.0.0.1:8000/
# → http://127.0.0.1:8000/docs/  (Swagger)
# → http://127.0.0.1:8000/admin/

# Терминал 2 — Vite
cd frontend
npm install
npm run dev
# → http://localhost:5173/
```

> Фронтенд обращается к API по `VITE_API_URL` (по умолчанию `http://127.0.0.1:8000`, см. `frontend/src/api/client.ts`); CORS уже разрешён для `localhost:5173`.

</details>

<details>
<summary><b>5️⃣ Проверить — 268 тестов бэкенда + 15 тестов фронтенда</b></summary>

```powershell
cd avto
python manage.py test --verbosity=2
# 268 tests OK — модели, auth, CRUD, права, гонка брони, календарь,
# верификация, сброс пароля, лимиты загрузок, blocked dates,
# допуск к брони (возраст/стаж/верификация), уникальность email, троттлинг чата,
# Celery-диспетчеризация email/SMS и fallback на поток, /health/ и /docs/,
# оплата и возвраты ЮKassa (создание, отмена, sync, webhook, проверка суммы,
# запрет старта без оплаты, идемпотентные повторы возврата)

cd frontend
npm test
# 15 tests OK — mediaUrl, apiErrorText, tokenStore, обновление и ротация JWT
```

</details>

<details>
<summary><b>6️⃣ Docker Compose — PostgreSQL + Redis + Celery worker + Gunicorn + Nginx</b></summary>

```powershell
docker compose up --build
# → http://localhost:8080/         (фронтенд)
# → http://localhost:8080/docs/    (Swagger)
# → http://localhost:8080/health/  (health-check)
# → http://localhost:8080/django-admin/ (админка, нужен createsuperuser)
docker compose exec backend python manage.py createsuperuser
docker compose logs -f worker    # задачи project.send_email / project.send_sms
```

Перед реальным деплоем задайте в окружении `SECRET_KEY`, `DEBUG=False`,
`ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` и HTTPS-флаги
(`SECURE_SSL_REDIRECT=True`, `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True`);
подробности — в `.env.example` и `docker-compose.yml`.

Для production используйте `docker-compose.prod.yml` + Caddy (автоматический HTTPS):
скопируйте `.env.production.example` в `.env.production`, заполните домен, пароли
и SMTP/Twilio/YOOKASSA_* и следуйте `DEPLOY.md`. В проде `ENABLE_API_DOCS=False` закрывает
`/docs/`, а `/health/` проверяет приложение и подключение к БД.

#### 💳 Онлайн-оплата ЮKassa (кратко)

1. В кабинете ЮKassa (https://yookassa.ru/my) возьмите `shopId` и секретный ключ
   (для проверки — тестовый магазин).
2. Заполните в `.env` (или `.env.production`):
   `YOOKASSA_SHOP_ID`, `YOOKASSA_SECRET_KEY`,
   `YOOKASSA_RETURN_URL=http://localhost:5173/rentals` (на проде —
   `https://<DOMAIN>/rentals`).
3. Webhook в кабинете: `https://<DOMAIN>/payments/yookassa/webhook/`
   (события `payment.succeeded`, `payment.canceled`, `refund.succeeded`,
   `refund.canceled`). Локально webhook не нужен: после возврата со страницы
   оплаты статус подтягивается через `POST /rental/<id>/payment/sync/`
   (кнопка «Проверить оплату»).
4. Отмена оплаченной аренды (`POST /rental/<id>/cancel/`) автоматически создаёт
   возврат на полную сумму через `POST /refunds`; активный возврат повторно не
   создаётся, ошибка API оставляет аренду подтверждённой и позволяет повторить
   возврат. Статус обновляется webhook или кнопкой «Проверить возврат»
   (`POST /rental/<id>/payment/sync/`).
5. Если ключи пустые — онлайн-оплата и возвраты выключены, старт аренды работает
   без неё. Когда оба ключа заданы, аренду со статусом `confirmed` нужно оплатить
   до «Начать аренду». Подробные комментарии-инструкции — в `settings.py`
   (блок «ЮKassa»), `project/payments.py` и `DEPLOY.md`.

</details>

---

## 🔗 URL

| URL | Что |
|---|---|
| `http://localhost:5173/` | Фронт Vite |
| `http://127.0.0.1:8000/docs/` | Swagger (в проде закрыт при `ENABLE_API_DOCS=False`) |
| `http://127.0.0.1:8000/health/` | Health-check (200 / 503) |
| `http://127.0.0.1:8000/admin/` | Админка (в Docker: `/django-admin/`) |
| `presentation_menu.html` | Выбери: бек / фронт |

---

## 🎬 Презентации

Открой `presentation_menu.html` → выбери:

| Файл | Что |
|---|---|
| `presentation_menu.html` | Меню |
| `presentation.html` | Бекенд (60+ endpoints, `mermaid`) |
| `presentation_frontend.html` | Фронт (16 страниц, `TanStack Query`) |

`← →` `F` полный экран.

---

## 📝 Заметки

- 📧 Email/SMS в `dev` — в консоль (`console.EmailBackend`, см. `.env.example`).
- 📨 Если `CELERY_BROKER_URL` не задан (обычный dev/тесты) — email/SMS отправляются в фоновом потоке через `on_commit`; если задан — через очередь Celery (`celery -A avto worker --loglevel=info`), при ошибке брокера — warning и fallback на поток. В Docker Compose Redis и worker уже настроены.
- 👤 `is_owner=false` по умолчанию → `renter`. Чтобы сдавать: `PATCH /auth/me/ {"is_owner":true}`.
- 🛡️ `is_staff` не выдаётся через API — только `createsuperuser`.
- 🔒 Финансы (`total_price`) видны только участникам аренды, админ — без сумм. Полная анонимность от админа невозможна: цены и календарь публичны, поэтому сумму можно оценить косвенно.

---

<div align="center">

**AVTO** · `Django 5.2` + `React 19` · `268 tests` · `60+ endpoints` · 2026

`Vite` `TanStack Query` `drf-yasg` `dayjs` `recharts`

</div>
