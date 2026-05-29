# Bot Gateway Layer

Этот документ описывает архитектуру нового слоя `Bot Gateway` для Telegram-ботов, который позволяет одному приложению aiogram обслуживать сразу несколько Telegram-ботов.

## Задача

Bot Gateway layer отвечает за:

- приём webhook-обновлений от нескольких ботов
- маршрутизацию обновлений в общий `Dispatcher`
- хранение и выдачу Bot-экземпляров по `bot_token`
- передачу правильного `api_key` в backend для каждого бота
- фоновый опрос событий из backend для всех подключённых ботов

## Архитектура

### Основные компоненты

- `bot/config/gateway_config.py`
  - загружает карту `BOT_TOKEN_MAP` из окружения
  - определяет `API_URL`, `REDIS_DSN`, `USE_REDIS_STORAGE`, хост/порт webhook

- `bot/bot_manager.py`
  - хранит `BotInfo(bot_token, api_key, bot)` для каждого токена
  - создаёт `aiogram.Bot` по требованию
  - возвращает список всех ботов и соответствующие `api_key`

- `bot/init_bot.py`
  - один общий `Dispatcher(dp)` для всей системы
  - выбирает `RedisStorage` или `MemoryStorage`
  - запускает создание бота при необходимости

- `bot/router.py`
  - принимает `bot_token` + `Update`
  - находит `Bot` и `api_key` для текущего бота
  - запускает `dp.feed_update(bot, update)` внутри контекста

- `bot/utils/context.py`
  - хранит текущий `bot_token` и `api_key` в `ContextVar`
  - позволяет API-утилитам использовать текущий ключ

- `bot/utils/api.py`
  - отправляет запросы в backend
  - автоматически использует `current_api_key` из контекста

- `bot/utils/events.py`
  - опрашивает backend по `/api/v1/events/` для каждого бота
  - отправляет уведомления через соответствующий `Bot`

- `bot/webhook.py`
  - FastAPI-приложение для приёма webhook-обновлений
  - запускает `poll_events` в startup
  - корректно закрывает все боты в shutdown

### Почему это работает

Вместо того чтобы создавать отдельное aiogram-приложение под каждый бот, здесь:

- один общий `Dispatcher(dp)` обрабатывает все события
- каждое событие получает контекст текущего `bot_token`
- backend-запросы выполняются с тем `api_key`, который соответствует именно этому боту

Это позволяет:

- не дублировать хэндлеры
- поддерживать единое приложение с общим FSM/стейтами
- легко добавлять новые токены через конфигурацию

## Что нужно настроить перед запуском

### 1. Установить зависимости

В корне `TG Bot Gateway`:

```bash
python -m pip install -r requirements.txt
```

### 2. Создать `.env`

В проекте должен быть файл `.env` с основными переменными.

Пример:

```env
API_URL=http://localhost:8000
BOT_TOKEN_MAP={"123:ABC": "api_key_for_business_1", "456:DEF": "api_key_for_business_2"}
USE_REDIS_STORAGE=false
REDIS_DSN=redis://localhost:6379/0
WEBHOOK_HOST=0.0.0.0
WEBHOOK_PORT=8001
```

или в кратком формате:

```env
BOT_TOKEN_MAP=123:ABC,456:DEF
```

### 3. (Опционально) Старый одноботовый режим

Если `BOT_TOKEN_MAP` не задан, используется fallback:

- `TELEGRAM_BOT_TOKEN`
- `BOT_API_KEY`

### 4. Проверить backend

Убедитесь, что `API_URL` указывает на рабочий backend и что `api_key` каждого бота существует и соответствует бизнесу.

## Как запустить

### Режим webhook

Запускаем FastAPI-приложение:

```bash
uvicorn bot.webhook:app --host 0.0.0.0 --port 8001
```

Для каждого бота зарегистрируйте webhook в Telegram:

```bash
curl -X POST "https://api.telegram.org/bot<TELEGRAM_BOT_TOKEN>/setWebhook" \
  -d "url=https://<your-domain>:8001/tg/<TELEGRAM_BOT_TOKEN>"
```

Если ваш бот использует HTTPS-сертификат, URL должен содержать правильный хост и порт.

### Режим polling

Запускаем локальный поллинг для всех зарегистрированных ботов:

```bash
python -m bot.gateway
```

Этот режим запускает `dp.start_polling(bot)` для каждого `Bot` из `BOT_TOKEN_MAP`.

### Фоновая задача событий

В обоих режимах выполняется `poll_events(bot_manager)`:

- webhook mode: задача стартует в `startup`
- polling mode: задача создаётся внутри `bot.gateway`

## Ключевые детали

- URL webhook `.../tg/{bot_token}` используется для маршрутизации по токену.
- `api_key` выбирается из `BOT_TOKEN_MAP` и прокидывается в backend-запросы.
- Хэндлеры находятся в `bot/handlers/*` и регистрируются в общем `Dispatcher`.
- `Dispatcher` работает с разными `Bot`-экземплярами, но общим набором логики.

## Примечания

- Если хотите добавить новый бот, просто расширьте `BOT_TOKEN_MAP`.
- Если нужен Webhook без токена в URL, можно позже изменить маршрутизацию на `bot_id` или `bot_username`.
- Если backend требует дополнительной авторизации, используйте `api_key` для соответствующего бизнеса.
