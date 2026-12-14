import asyncio

from fastapi import FastAPI, Request, HTTPException, Header
from aiogram.types import Update
from bot.router import route_update
from bot.bot_manager import bot_manager
from bot.utils.api import close_http_client
from bot.utils.events import poll_events
from bot.services.analytics_reports import start_analytics_report_consumer
from bot.utils.logger import logger
from bot.db.session import SessionFactory, dispose_engine
from bot.runtime_api import runtime_router
from bot.repository.telegram_repository import TelegramBotRepository

# Импортируем хэндлеры для регистрации в общем Dispatcher
import bot.handlers.client  # noqa: F401
import bot.handlers.admin  # noqa: F401
import bot.handlers.staff  # noqa: F401
import bot.handlers.services  # noqa: F401
import bot.handlers.analytics  # noqa: F401

app = FastAPI(title="Telegram Bot Gateway")
app.include_router(runtime_router)

event_task = None
analytics_report_task = None

@app.on_event("startup")
async def startup_event():
    global event_task, analytics_report_task
    async with SessionFactory() as session:
        await bot_manager.initialize(session)
        repository = TelegramBotRepository(session)
        for record in await repository.get_active_bots():
            await bot_manager.start_runtime_bot(record)
    logger.info("gateway_webhook_startup", bot_count=len(bot_manager.get_registered_tokens()))
    event_task = app.state.event_task = asyncio.create_task(poll_events(bot_manager))
    analytics_report_task = start_analytics_report_consumer(bot_manager)


@app.on_event("shutdown")
async def shutdown_event():
    global event_task, analytics_report_task
    if event_task is not None:
        event_task.cancel()
        try:
            await event_task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
    if analytics_report_task is not None:
        analytics_report_task.cancel()
        try:
            await analytics_report_task
        except asyncio.CancelledError:
            pass
    await bot_manager.close_all()
    await close_http_client()
    await dispose_engine()
    logger.info("gateway_webhook_shutdown")


@app.post("/webhook/{bot_tg_id}")
async def receive_update_by_bot_id(bot_tg_id: int, request: Request):
    """
    Webhook endpoint with bot index in path: /webhook/0, /webhook/1, etc.
    """
    try:
        payload = await request.json()
    except Exception as exc:
        logger.error("invalid_webhook_payload", error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    bot_token = bot_manager.get_token_by_tg_id(bot_tg_id)
    if bot_token is None:
        raise HTTPException(status_code=404, detail="Bot not found")

    logger.info("webhook_received_by_bot_id", bot_id=bot_tg_id)

    try:
        update = Update(**payload)
    except Exception as exc:
        logger.error("invalid_update_object", bot_token=bot_token[:20], error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid Telegram update")

    await route_update(bot_token, update)
    return {"status": "ok"}


@app.get("/healthz")
async def healthcheck():
    return {"status": "ok"}
