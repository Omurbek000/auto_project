<div align="center">

# 🚗 AVTO · Car Rental Platform

### Маркетплейс аренды автомобилей

<p>
  <img src="https://img.shields.io/badge/Django-5.2-092E20?style=for-the-badge&logo=django&logoColor=white"/>
  <img src="https://img.shields.io/badge/DRF-3.15-FF1709?style=for-the-badge&logo=django&logoColor=white"/>
  <img src="https://img.shields.io/badge/React-18-61DAFB?style=for-the-badge&logo=react&logoColor=black"/>
  <img src="https://img.shields.io/badge/TypeScript-5-3178C6?style=for-the-badge&logo=typescript&logoColor=white"/>
  <img src="https://img.shields.io/badge/Vite-6-646CFF?style=for-the-badge&logo=vite&logoColor=white"/>
  <img src="https://img.shields.io/badge/TanStack_Query-5-FF4154?style=for-the-badge&logo=react-query&logoColor=white"/>
</p>

<p>
  <img src="https://img.shields.io/badge/status-production_ready-10B981?style=flat-square"/>
  <img src="https://img.shields.io/badge/tests-128_passing-10B981?style=flat-square"/>
  <img src="https://img.shields.io/badge/endpoints-60+-4F8CFF?style=flat-square"/>
  <img src="https://img.shields.io/badge/pages-15-4F8CFF?style=flat-square"/>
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
| 🗄️ | **SQLite** | `dev` (Postgres на проде) | `settings.py:DATABASES` |
| 🔎 | **django-filter** | `CarFilter`, `RentalFilter` | `filters.py:8` |
| 📖 | **drf-yasg** | Swagger `/docs/` | `urls.py:docs` |
| 📧 | **SMTP/Twilio** | Email/SMS в консоль dev | `services.py` |
| 🌐 | **CORS** | `Vite :5173` | `settings.py:CORS_ALLOWED_ORIGINS` |

### ⚛️ Фронтенд `frontend/`

| | Технология | Зачем |
|---|---:|---|
| ⚛️ | **React 18 + Vite 6** | HMR, `5173` |
| 🔷 | **TypeScript 5** | `types/api.ts` все модели |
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
│   ├── avto/                 # settings, urls, wsgi
│   └── project/
│       ├── models.py         # User, Car, Rental, CarImage, Feedback, ChatMessage, AuditLog
│       ├── views.py          # 60+ endpoints (ViewSet + generics)
│       ├── serializers.py    # validate_dates, PrimaryKeyRelatedField
│       ├── permissions.py    # IsOwner, IsRenter
│       ├── signals.py        # post_save → Car.is_available
│       ├── services.py       # send_email, Audit
│       ├── filters.py        # CarFilter (price, fuel, city)
│       ├── pagination.py     # PageNumberPagination 10
│       └── tests.py          # 128 tests
├── ⚛️ frontend/src/
│   ├── api/axios.ts          # baseURL, interceptors
│   ├── types/api.ts          # Car, Rental, User
│   ├── pages/ (15)           # Catalog, CarDetail, Calendar, Chat, Dashboard
│   ├── components/           # CarCard, Calendar, Charts, ui/*
│   ├── features/auth/        # AuthContext
│   └── index.css             # glassmorphism
├── 🎬 presentation*.html     # меню · бек · фронт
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
python manage.py shell -c "from django.contrib.auth.models import User; print(User.objects.count())"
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

> `Vite` проксирует `/api/` на `127.0.0.1:8000` (см. `vite.config.ts` + `SETUP_GUIDE.txt`).

</details>

<details>
<summary><b>5️⃣ Проверить — 128 тестов</b></summary>

```powershell
cd avto
python manage.py test --verbosity=2
# 128 tests OK — модели, auth, CRUD, права, гонка брони, календарь
```

</details>

---

## 🔗 URL

| URL | Что |
|---|---|
| `http://localhost:5173/` | Фронт Vite |
| `http://127.0.0.1:8000/docs/` | Swagger |
| `http://127.0.0.1:8000/admin/` | Админка |
| `presentation_menu.html` | Выбери: бек / фронт |

---

## 🎬 Презентации

Открой `presentation_menu.html` → выбери:

| Файл | Что |
|---|---|
| `presentation_menu.html` | Меню |
| `presentation.html` | Бекенд (60+ endpoints, `mermaid`) |
| `presentation_frontend.html` | Фронт (15 страниц, `TanStack Query`) |

`← →` `F` полный экран.

---

## 📝 Заметки

- 📧 Email/SMS в `dev` — в консоль (`console.EmailBackend`, см. `.env.example`).
- 👤 `is_owner=false` по умолчанию → `renter`. Чтобы сдавать: `PATCH /auth/me/ {"is_owner":true}`.
- 🛡️ `is_staff` не выдаётся через API — только `createsuperuser`.
- 🔒 Финансы (`total_price`) видны только участникам аренды, админ — без сумм.

---

<div align="center">

**AVTO** · `Django 5.2` + `React 18` · `128 tests` · `60+ endpoints` · 2026

`Vite` `TanStack Query` `drf-yasg` `dayjs` `recharts`

</div>
