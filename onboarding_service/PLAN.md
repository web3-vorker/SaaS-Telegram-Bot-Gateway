# Onboarding Service — архитектура и план реализации

## 1. Цель

Добавить в SaaS автоматическое подключение новых бизнесов без ручной работы разработчика.

Сейчас бизнес создаётся вручную через `dev_bot`, а Telegram-боты подключённых бизнесов задаются в `.env` Telegram Gateway. Это мешает автоматизации.

Целевая схема:

1. Владелец запускает отдельного onboarding Telegram-бота.
2. Указывает название бизнеса.
3. Передаёт token своего Telegram-бота.
4. Система проверяет token.
5. Владелец оплачивает подписку.
6. После подтверждения оплаты система автоматически:
   - создаёт `Business` в основном Backend;
   - получает/создаёт `api_key`;
   - регистрирует Telegram-бота в Gateway;
   - активирует подписку;
   - сообщает владельцу об успешном подключении.

---

# 2. Архитектурное решение

Система состоит из трёх независимых компонентов:

```text
                         ┌─────────────────────────┐
                         │      Main Backend       │
                         │                         │
                         │ Business                │
                         │ Clients                 │
                         │ Services                │
                         │ Staff                   │
                         │ Appointments            │
                         │ Booking logic           │
                         └────────────▲────────────┘
                                      │
                                      │ HTTP API
                                      │
┌──────────────────────┐      ┌───────┴─────────────┐      ┌──────────────────────┐
│ Onboarding Telegram  │      │  Onboarding Service │      │     TG Gateway       │
│ Bot                  │─────►│                     │─────►│                      │
│                      │      │ Registration        │      │ Telegram bots        │
│ UI для владельца     │      │ Payments            │      │ aiogram              │
│ FSM                  │      │ Subscriptions       │      │ Webhooks / polling   │
└──────────────────────┘      │ Provisioning        │      └──────────┬───────────┘
                              └─────────────────────┘                 │
                                      │                               │
                                      ▼                               ▼
                              Onboarding DB                    Gateway DB
```

## 3. Ответственность компонентов

### Main Backend

Основной Backend отвечает исключительно за домен системы онлайн-записи.

Он знает о:

- бизнесах;
- клиентах;
- сотрудниках;
- услугах;
- расписаниях;
- бронированиях;
- бизнес-правилах приложения.

Он **не должен знать о Telegram-ботах**:

- не хранит `bot_token`;
- не создаёт `aiogram.Bot`;
- не управляет webhook/polling;
- не работает напрямую с Telegram Bot API;
- не содержит платёжную интеграцию onboarding-системы.

Существующий `/dev/*` API остаётся внутренним инструментом разработчика/super-admin.

---

### TG Gateway

Gateway отвечает исключительно за интеграцию с Telegram.

Он знает о:

- Telegram bot token;
- Telegram bot ID;
- username бота;
- webhook/polling;
- aiogram;
- Telegram updates;
- отправке сообщений;
- связи Telegram-бота с `api_key` бизнеса.

Gateway должен иметь собственную БД.

Он не должен получать данные о Telegram-ботах из `.env` как основной источник конфигурации.

---

### Onboarding Service

Это отдельный небольшой backend, отвечающий за жизненный цикл подключения нового бизнеса.

Его ответственность:

- регистрация владельца;
- onboarding FSM/state;
- сбор данных для регистрации;
- проверка Telegram bot token;
- создание платежа;
- обработка webhook от платёжного провайдера;
- подписки;
- состояние процесса provisioning;
- создание Business в Main Backend;
- регистрация Telegram-бота через Gateway;
- повторные попытки при временных ошибках;
- уведомление владельца через onboarding Telegram-бота.

Onboarding Service является **оркестратором**, а не владельцем логики Main Backend или Gateway.

---

# 4. Собственные БД

Каждый сервис владеет своей БД.

```text
Main Backend
    └── Main Backend DB

Onboarding Service
    └── Onboarding DB

TG Gateway
    └── Gateway DB
```

Сервис не должен напрямую писать в БД другого сервиса.

Правило:

```text
Onboarding → HTTP API → Main Backend
Onboarding → HTTP API → Gateway

Gateway → Gateway DB
Main Backend → Main Backend DB
Onboarding → Onboarding DB
```

## Почему нельзя дать Onboarding прямой доступ к Gateway DB

Не делать:

```text
Onboarding Service
       │
       │ SQL
       ▼
Gateway DB
```

Это создаёт сильную связанность с внутренней схемой Gateway.

Правильно:

```text
Onboarding Service
       │
       │ HTTP
       ▼
Gateway API
       │
       ▼
Gateway DB
```

Gateway сам отвечает за то, как именно зарегистрировать Telegram-бота.

---

# 5. Gateway DB

Предлагается создать отдельную таблицу для Telegram-ботов.

Примерная модель:

```text
TelegramBot
-----------
id
bot_tg_id
bot_username
bot_token
api_key
owner_tg_id
is_active
created_at
connected_at
```

Названия и дополнительные поля можно изменить при реализации.

Важно:

- `bot_token` является секретом;
- token нельзя писать в обычные логи;
- token нельзя возвращать пользователю после получения;
- желательно хранить token зашифрованным;
- доступ к таблице должен быть ограничен;
- необходимо предусмотреть уникальность `bot_tg_id`;
- желательно иметь статус регистрации вместо одного `is_active`, если это потребуется текущей реализацией Gateway.

---

# 6. Изменение Gateway: убрать bot credentials из .env

## Текущая проблема

Сейчас Gateway получает список подключённых ботов из `.env`.

Условно:

```text
.env
 ├── BOT_1_TOKEN
 ├── BOT_1_API_KEY
 ├── BOT_2_TOKEN
 ├── BOT_2_API_KEY
 └── ...
```

Это означает, что для подключения нового бизнеса нужно:

1. изменить `.env`;
2. добавить token;
3. добавить соответствующий `api_key`;
4. перезапустить Gateway.

Для автоматического onboarding это неприемлемо.

## Целевое состояние

`.env` должен содержать только конфигурацию самого Gateway:

```env
BACKEND_URL=...
INTERNAL_API_KEY=...
WEBHOOK_BASE_URL=...
DATABASE_URL=...
```

Telegram-боты должны находиться в Gateway DB.

---

# 7. Динамическая регистрация бота в Gateway

Gateway должен предоставить внутренний API для регистрации бота.

Например:

```http
POST /internal/bots/register
```

Запрос:

```json
{
    "bot_token": "...",
    "api_key": "...",
    "owner_tg_id": 123456789
}
```

Gateway:

1. получает запрос;
2. проверяет внутреннюю авторизацию;
3. валидирует Telegram token через Telegram Bot API (`getMe`);
4. получает `bot_tg_id` и username;
5. проверяет, что бот ещё не подключён;
6. сохраняет данные в Gateway DB;
7. создаёт `aiogram.Bot`;
8. добавляет бота в runtime `BotManager`;
9. регистрирует webhook либо запускает polling — в зависимости от используемой модели Gateway;
10. возвращает результат.

Важно: конкретный API endpoint и DTO нужно согласовать с существующей структурой Gateway.

---

# 8. Синхронизация Gateway

Помимо непосредственного `register` желательно иметь механизм восстановления состояния.

Например, Gateway при запуске:

```text
Gateway startup
    ↓
GET active bot configurations
    ↓
создать BotInfo / aiogram.Bot
    ↓
зарегистрировать runtime
```

Возможен также периодический sync.

Это нужно, чтобы перезапуск Gateway не приводил к потере подключённых ботов.

Идея:

```text
Gateway DB = source of truth для подключённых Telegram-ботов

Runtime Gateway = временное состояние
```

То есть после рестарта runtime восстанавливается из БД.

---

# 9. Onboarding Telegram Bot

Это отдельный Telegram-бот.

Он предназначен только для владельцев бизнеса.

Примерный flow:

```text
/start
   ↓
Выбор тарифа
   ↓
Название бизнеса
   ↓
Telegram bot token
   ↓
Проверка token
   ↓
Показать данные и стоимость
   ↓
Создать payment
   ↓
Кнопка оплаты
   ↓
Ожидание webhook
   ↓
Provisioning
   ↓
"Бизнес успешно подключён"
```

## Owner Telegram ID

Вводить `owner_tg_id` вручную не нужно.

Onboarding Bot получает его из Telegram:

```python
owner_tg_id = message.from_user.id
```

Это надёжнее текущего developer flow, где ID вводится вручную.

---

# 10. Проверка bot token

До создания платежа желательно проверить token.

Onboarding Service может обратиться к Telegram Bot API или сделать это через Gateway.

Предпочтительно определить отдельную ответственную сторону.

Поскольку Gateway является владельцем Telegram-интеграции, архитектурно можно сделать:

```text
Onboarding
    ↓
Gateway.validate_bot_token
    ↓
Telegram getMe
```

Либо Onboarding временно вызывает Telegram API сам.

Для минимизации Telegram-логики в Onboarding лучше постепенно отдавать Telegram-specific операции Gateway.

После успешной проверки нужно сохранить:

- `bot_tg_id`;
- `bot_username`;

и не показывать token обратно пользователю.

---

# 11. Payment flow

Платёжная система находится в Onboarding Service.

Основной Backend не должен знать детали YooKassa/другого payment provider.

Общая схема:

```text
Onboarding Bot
      ↓
Onboarding Service
      ↓
Payment Provider
      ↓
Webhook
      ↓
Onboarding Service
```

Не считать успешной оплатой:

- нажатие кнопки;
- возврат пользователя на страницу;
- redirect после оплаты.

Источник истины — webhook платёжного провайдера.

---

# 12. Payment idempotency

Webhook может прийти несколько раз.

Поэтому платежи должны быть идемпотентными.

Например:

```text
Payment
-------
id
provider
provider_payment_id UNIQUE
amount
currency
status
created_at
updated_at
```

При webhook:

```text
payment.succeeded
      ↓
найти payment
      ↓
если уже processed:
    вернуть 200
    ничего не делать
иначе:
    обработать
```

При создании платежа использовать idempotency key.

---

# 13. Связь Payment с Onboarding

Платёж должен однозначно связываться с конкретным onboarding-процессом.

Например:

```text
OnboardingSession
-----------------
id
owner_tg_id
business_name
bot_token
bot_tg_id
bot_username
status
created_at
```

При создании платежа:

```json
{
    "metadata": {
        "onboarding_id": "..."
    }
}
```

Webhook получает `onboarding_id` и находит соответствующую onboarding-сессию.

Не доверять `business_id`, переданному пользователем.

---

# 14. Provisioning после успешной оплаты

После `payment.succeeded` Onboarding Service запускает provisioning.

Логика:

```text
payment.succeeded
       ↓
1. Создать Business в Main Backend
       ↓
2. Получить business_id + api_key
       ↓
3. Зарегистрировать Telegram Bot в Gateway
       ↓
4. Активировать subscription
       ↓
5. Завершить onboarding
       ↓
6. Уведомить владельца
```

Но это не должно быть одной гигантской транзакцией.

---

# 15. Обработка частичного успеха

Критически важный сценарий:

```text
Payment = SUCCESS
Backend Business = CREATED
Gateway registration = FAILED
```

Нельзя откатывать успешный платёж обычным DB rollback.

Поэтому Onboarding должен хранить состояние provisioning.

Например:

```text
OnboardingSession
-----------------
payment_status
backend_status
gateway_status
overall_status
```

Возможный статус:

```text
payment_status = succeeded
backend_status = created
gateway_status = pending
overall_status = provisioning
```

После этого система повторяет попытку:

```text
retry → Gateway
```

После успешной регистрации:

```text
gateway_status = registered
overall_status = completed
```

Это можно реализовать сначала простым background worker/retry-механизмом, а позже при необходимости вынести в полноценную очередь.

---

# 16. Порядок создания ресурсов

Рекомендуемый порядок:

```text
1. Payment succeeded
2. Create Business in Main Backend
3. Save received business_id/api_key
4. Register bot in Gateway
5. Mark subscription active
6. Mark onboarding completed
7. Notify owner
```

Если Gateway недоступен:

```text
Business создан
Gateway pending
Onboarding provisioning
```

и процесс продолжается после retry.

---

# 17. API между Onboarding и Main Backend

Нужен отдельный внутренний endpoint.

Например:

```http
POST /internal/businesses
```

Onboarding отправляет:

```json
{
    "name": "My Business",
    "owner_tg_id": 123456789,
    "working_hours_start": "09:00",
    "working_hours_end": "18:00"
}
```

Main Backend:

1. валидирует внутреннюю авторизацию;
2. создаёт Business;
3. генерирует `api_key`;
4. возвращает:

```json
{
    "business_id": 42,
    "api_key": "..."
}
```

Лучше вынести создание Business в сервисный слой, чтобы не дублировать текущую логику `/dev/business/`.

---

# 18. API между Onboarding и Gateway

Например:

```http
POST /internal/bots/register
```

```json
{
    "bot_token": "...",
    "api_key": "...",
    "owner_tg_id": 123456789
}
```

Gateway самостоятельно:

- проверяет token;
- определяет Telegram bot ID;
- сохраняет credentials;
- создаёт runtime bot;
- настраивает webhook/polling.

Onboarding не должен знать внутреннюю структуру Gateway DB.

---

# 19. Внутренняя авторизация

Оба внутренних API должны быть защищены.

Например:

```text
Onboarding → Main Backend
Authorization: Bearer <service-secret>
```

и:

```text
Onboarding → Gateway
Authorization: Bearer <service-secret>
```

Не использовать публичные пользовательские endpoints для provisioning.

Также не использовать `developer_key` как универсальный ключ всех сервисов.

Желательно иметь отдельные service credentials:

```text
ONBOARDING_TO_BACKEND_SECRET
ONBOARDING_TO_GATEWAY_SECRET
```

Позже при необходимости можно перейти на более полноценную service-to-service authentication.

---

# 20. Что делать с существующим dev_bot

`dev_bot` не нужно удалять.

Он остаётся внутренним developer/super-admin инструментом.

Он может продолжать выполнять:

- список бизнесов;
- создание бизнеса вручную;
- удаление;
- deactivate/reactivate;
- управление staff;
- управление services;
- управление schedules.

Однако автоматический onboarding не должен зависеть от `dev_bot`.

То есть:

```text
Developer
   ↓
dev_bot
   ↓
/dev/*

Business owner
   ↓
onboarding_bot
   ↓
Onboarding Service
   ↓
internal APIs
```

---

# 21. Что НЕ должно появиться

Не делать:

```text
Main Backend
 ├── Telegram Bot API
 ├── aiogram
 ├── Payment Provider
 ├── onboarding FSM
 └── Gateway DB access
```

Не делать:

```text
Onboarding → SQL → Gateway DB
```

Не делать:

```text
Onboarding → Main Backend DB
```

Не делать:

```text
Gateway → Main Backend DB
```

Сервисы общаются через API.

---

# 22. Этапы реализации

## Этап 1 — Gateway DB

Цель: полностью убрать список Telegram-ботов из `.env`.

Задачи:

- ✅ выбрать DB (PostgreSQL);
- ✅ добавить модели Gateway;
- ✅ добавить Alembic migrations;
- ✅ перенести `bot_token`, `api_key`, `owner_tg_id`;
- ✅ добавить `bot_tg_id` / username;
- ✅ сделать repository/service для работы с ботами;
- ✅ реализовать загрузку активных ботов при старте;
- ✅ адаптировать `BotManager`/runtime;
- ✅ убрать зависимость от bot list из `.env`;
- ✅ проверить webhook/polling;
- ✅ убедиться, что после рестарта Gateway боты восстанавливаются из БД.

Результат:

```text
.env
  ↓
конфигурация Gateway

Gateway DB
  ↓
все подключённые Telegram-боты
```

---

## Этап 2 — Internal Gateway API

Задачи:

- ✅ endpoint регистрации бота;
- ✅ endpoint удаления/деактивации бота;
- ✅ internal authentication;
- ✅ token validation;
- ✅ регистрация runtime bot;
- ✅ webhook/polling registration;
- ✅ обработка duplicate bot;
- ✅ безопасная обработка token;
- ✅ idempotency регистрации.

---

## Этап 3 — Internal Main Backend API

Задачи:

- [ ] endpoint создания Business для onboarding;
- [ ] internal authentication;
- [ ] вынести генерацию `api_key` в сервис;
- [ ] убрать дублирование с `/dev/business/`;
- [ ] возвращать `business_id` и `api_key`;
- [ ] добавить идемпотентность, если потребуется retry onboarding.

---

## Этап 4 — Onboarding Service

Создать отдельный backend.

Предполагаемый стек:

```text
Python
FastAPI
SQLAlchemy
PostgreSQL
```

Задачи:

- [ ] структура проекта;
- [ ] конфигурация;
- [ ] DB;
- [ ] модели onboarding;
- [ ] payment models;
- [ ] subscription models;
- [ ] HTTP client для Main Backend;
- [ ] HTTP client для Gateway;
- [ ] provisioning service;
- [ ] retry/error handling;
- [ ] webhook endpoint payment provider.

---

## Этап 5 — Onboarding Telegram Bot

Задачи:

- [ ] `/start`;
- [ ] FSM;
- [ ] ввод названия бизнеса;
- [ ] ввод bot token;
- [ ] валидация token;
- [ ] подтверждение данных;
- [ ] создание payment;
- [ ] кнопка оплаты;
- [ ] ожидание результата;
- [ ] отображение provisioning;
- [ ] успешное завершение;
- [ ] обработка ошибок.

---

## Этап 6 — Payment Provider

Задачи:

- [ ] создать аккаунт/магазин у выбранного провайдера;
- [ ] реализовать создание платежа;
- [ ] idempotency;
- [ ] metadata с onboarding ID;
- [ ] webhook;
- [ ] проверку подписи/подлинности webhook согласно документации провайдера;
- [ ] обработку `payment.succeeded`;
- [ ] обработку отмены/ошибки;
- [ ] хранение payment ID;
- [ ] subscription lifecycle.

Автоплатежи/recurring payments лучше добавлять после того, как базовый одноразовый платёж стабильно работает.

---

# 23. Subscription lifecycle

Минимально предусмотреть:

```text
pending
active
expired
cancelled
```

Позже можно добавить:

```text
past_due
```

При истечении подписки:

```text
Subscription expired
       ↓
Onboarding/Subscription service
       ↓
Main Backend → deactivate Business
       ↓
Gateway → deactivate bot
```

При продлении:

```text
payment.succeeded
       ↓
Subscription active
       ↓
Business active
       ↓
Gateway bot active
```

---

# 24. Важное правило о `api_key`

`api_key` является связующим credential между Gateway и Main Backend.

Поэтому:

```text
Main Backend
    ↓
создаёт api_key

Onboarding
    ↓
получает api_key

Gateway
    ↓
хранит api_key
```

Gateway использует его при своих запросах:

```http
X-API-Key: <business_api_key>
```

Это соответствует существующей архитектуре Gateway.

---

# 25. Итоговая архитектура

```text
                         INTERNET
                             │
                    ┌────────┴────────┐
                    │ Onboarding Bot  │
                    └────────┬────────┘
                             │
                             ▼
                 ┌──────────────────────┐
                 │ Onboarding Service   │
                 │                      │
                 │ Registration         │
                 │ Payments             │
                 │ Subscription         │
                 │ Provisioning         │
                 └───────┬───────┬──────┘
                         │       │
                    HTTP │       │ HTTP
                         │       │
              ┌──────────▼─┐   ┌─▼──────────────┐
              │   Backend  │   │   TG Gateway   │
              │            │   │                │
              │ Booking    │   │ Telegram       │
              │ Business   │   │ Bots           │
              │ Services   │   │ Webhooks       │
              │ Clients    │   │ aiogram        │
              └──────┬─────┘   └───────┬────────┘
                     │                 │
                     ▼                 ▼
                Backend DB         Gateway DB
```

Главный принцип архитектуры:

> **Каждый сервис владеет своим доменом и своей БД. Другие сервисы взаимодействуют с ним через API, а не через его БД.**

В этой архитектуре:

- Main Backend владеет booking-доменом;
- TG Gateway владеет Telegram-доменом;
- Onboarding Service владеет регистрацией, платежами и provisioning;
- Onboarding Service координирует создание ресурсов в остальных двух сервисах;
- Gateway DB является source of truth для подключённых Telegram-ботов;
- `.env` больше не используется как хранилище списка бизнес-ботов.
