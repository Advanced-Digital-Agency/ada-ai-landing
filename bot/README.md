# ADA bot — заявки с сайта в Telegram

Отдельный лёгкий сервис: принимает заявки от `backend/`, присылает их вам и
команде в Telegram, меняет статусы заявок прямо из чата.

```
сайт → backend (FastAPI) ──HMAC──▶ bot (aiogram) ──▶ Telegram
                                        │
                                        └── SQLite: заявки, аккаунты, сессии, доставки
```

## Почему так

* **Long polling, а не webhook.** Не нужен домен, TLS и правки nginx/Caddy —
  сервис не открывает ни одного порта наружу и не мешает другим проектам на VPS.
* **Своя SQLite рядом с ботом.** Заявка сначала сохраняется, потом рассылается.
  Если Telegram или сайт недоступны, ничего не теряется: доставка повторяется.
* **Токен не обязателен для запуска.** Без `BOT_TOKEN` сервис поднимается в
  degraded-режиме, принимает заявки в базу и дошлёт их, когда токен появится.
* **Один процесс, WAL, короткие транзакции.** Ориентир по памяти — 40–70 МБ RSS,
  база растёт на единицы мегабайт на сотни заявок.

## Переменные окружения

| Переменная | Назначение |
| --- | --- |
| `BOT_TOKEN` | токен от [@BotFather](https://t.me/BotFather) |
| `BOT_OWNER_IDS` | ваши Telegram ID через запятую: полный доступ без логина |
| `BOT_INTAKE_SECRET` | секрет HMAC, тот же что у backend (`openssl rand -hex 32`) |
| `BOT_INTAKE_URL` | на стороне backend: `http://bot:8081/internal/leads` |
| `BOT_DB_PATH` | путь к базе, в Docker — `/data/bot.db` |
| `ADA_API_URL` | адрес API сайта, по умолчанию `http://backend:8000` |
| `ADMIN_TOKEN` | bearer-токен админ-API (`ADMIN_TOKEN` из корневого `.env`) |
| `BOT_ADMIN_LOGIN` / `BOT_ADMIN_PASSWORD` | логин и пароль входа в админ-панель (`/admin`); пароль синхронизируется при старте |
| `BOT_SESSION_TTL_DAYS` | срок сессии входа, по умолчанию 30 |
| `BOT_LOGIN_MAX_ATTEMPTS` / `BOT_LOGIN_LOCK_SECONDS` | защита от перебора пароля |

Все переменные бот читает из общего `.env` в корне проекта.

## Запуск

### 1. Создать бота и узнать свой ID

1. Напишите [@BotFather](https://t.me/BotFather) → `/newbot` → скопируйте токен.
2. Напишите [@userinfobot](https://t.me/userinfobot) → узнайте свой `id`.
3. Заполните в `.env`:

```dotenv
BOT_TOKEN=123456:AA...
BOT_ADMIN_LOGIN=ada
BOT_ADMIN_PASSWORD=<пароль>
BOT_INTAKE_SECRET=<openssl rand -hex 32>
ADMIN_TOKEN=<тот же, что у backend>
```

`BOT_INTAKE_SECRET` должен совпадать у backend и bot — иначе заявки не примутся.

### 2. Запустить

Docker (как на сервере):

```bash
docker compose up -d --build bot
docker compose logs -f bot
```

Локально без Docker:

```bash
cd bot
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env           # заполнить значения
python -m app.main
```

Проверка живости:

```bash
curl http://127.0.0.1:8081/health
# {"status":"ok","bot":"configured","intake":"configured","pending_leads":0}
```

### 3. Вход в админ-панель

Логин и пароль задаются только в `BOT_ADMIN_LOGIN` / `BOT_ADMIN_PASSWORD`.
В боте отправьте `/admin`, затем логин и пароль — пароль бот удалит из чата.
Аккаунт администратора и его пароль синхронизируются при каждом старте.

Дополнительно можно указать `BOT_OWNER_IDS`: владельцу вход не нужен.
Остальным доступ выдаёт администратор:

```
/useradd ivan
```

Бот пришлёт логин и сгенерированный пароль в личку. Сменить пароль:

```bash
docker compose exec bot python -m app.cli reset-password owner
```

## Команды

| Команда | Что делает |
| --- | --- |
| `/start` | сводка по заявкам и последние пять |
| `/leads [статус] [N]` | список, например `/leads new 20` |
| `/lead ADA-XXXXXX` | карточка заявки с кнопками статуса |
| `/stats` | счётчики по статусам |
| `/admin` | вход в админ-панель: запросит логин и пароль из env |
| `/login логин пароль` / `/logout` | вход по выданному доступу и выход |
| `/whoami` | роль и привязка Telegram |
| `/mute` / `/unmute` | уведомления о новых заявках |
| `/useradd`, `/userdel`, `/useron`, `/users` | управление доступами (админ) |
| `/id` | ваш Telegram ID |
| `/help` | вся шпаргалка |

Кнопки под заявкой («В работу», «Связались», «Успех», «Отказ») сразу пишут
новый статус в базу сайта через `PATCH /api/admin/leads/{public_id}`.
Если сайт не ответил, статус в боте не меняется — расхождений не будет.

## Роли

* **owner** (`BOT_OWNER_IDS`) — всё, заявки приходят всегда.
* **admin** — управляет доступами и статусами.
* **operator** — видит заявки и меняет статусы.
* **viewer** — только смотрит.

## Безопасность

* пароли — scrypt с индивидуальной солью, в базе только хэш;
* перебор пароля ограничен: 5 попыток, затем блокировка на 15 минут;
* сообщение с паролем бот удаляет из чата;
* intake подписан HMAC-SHA256 и меткой времени (±5 минут), порт не публикуется;
* бот не имеет доступа к PostgreSQL сайта — только к админ-API по токену;
* в контейнере работает непривилегированный пользователь.

## Диск и память

* `mem_limit: 192m`, лимит логов 5 МБ × 2 файла;
* SQLite в режиме WAL, `synchronous=NORMAL`, автоматический checkpoint;
* заявки старше 50 неудачных попыток доставки перестают ретраиться;
* `docker compose` уже чистит кэш сборки в `scripts/deploy.sh`.

Обслуживание базы (необязательно, раз в месяцы):

```bash
docker compose exec bot python -c "import sqlite3;c=sqlite3.connect('/data/bot.db');c.execute('VACUUM');c.commit()"
```

## Что дальше

* Токен добавляется в `.env` → `docker compose up -d bot`, накопленные заявки
  уйдут автоматически в течение минуты.
* Резервная копия: `/data/bot.db` (том `botdata`).
