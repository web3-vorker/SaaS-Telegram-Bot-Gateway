import asyncio

from fastapi import FastAPI, Request, HTTPException, Header
from aiogram.types import Update
from bot.router import route_update
from bot.config.gateway_config import gateway_config
from bot.bot_manager import bot_manager
from bot.utils.events import poll_events
from bot.utils.logger import logger

# Импортируем хэндлеры для регистрации в общем Dispatcher
import bot.handlers.client  # noqa: F401
import bot.handlers.admin  # noqa: F401
import bot.handlers.staff  # noqa: F401
import bot.handlers.services  # noqa: F401

app = FastAPI(title="Telegram Bot Gateway")

event_task = None

@app.on_event("startup")
async def startup_event():
    global event_task
    logger.info("gateway_webhook_startup", bot_count=len(gateway_config.bot_token_map))
    event_task = app.state.event_task = asyncio.create_task(poll_events(bot_manager))


@app.on_event("shutdown")
async def shutdown_event():
    global event_task
    if event_task is not None:
        event_task.cancel()
        try:
            await event_task
        except Exception:
            pass
    await bot_manager.close_all()
    logger.info("gateway_webhook_shutdown")


@app.post("/")
async def receive_update(request: Request):
    """
    Root webhook endpoint - simplest possible path
    """
    try:
        payload = await request.json()
    except Exception as exc:
        logger.error("invalid_webhook_payload", error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    # Get registered tokens
    registered_tokens = list(gateway_config.bot_token_map.keys())
    
    if not registered_tokens:
        logger.error("no_registered_tokens")
        raise HTTPException(status_code=500, detail="No bots registered")
    
    # For now, route to first bot (we'll improve routing later)
    bot_token = registered_tokens[0]
    logger.info("webhook_received_at_root", webhook_route="/", payload_keys=list(payload.keys()))

    try:
        update = Update(**payload)
    except Exception as exc:
        logger.error("invalid_update_object", bot_token=bot_token[:20], error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid Telegram update")

    await route_update(bot_token, update)
    return {"status": "ok"}


@app.post("/webhook/{bot_id}")
async def receive_update_indexed(bot_id: str, request: Request):
    """
    Webhook endpoint with bot index in path: /webhook/0, /webhook/1, etc.
    """
    try:
        payload = await request.json()
    except Exception as exc:
        logger.error("invalid_webhook_payload", error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    registered_tokens = list(gateway_config.bot_token_map.keys())
    
    try:
        bot_index = int(bot_id)
        if 0 <= bot_index < len(registered_tokens):
            bot_token = registered_tokens[bot_index]
        else:
            logger.warning("webhook_invalid_bot_id", bot_id=bot_id, available_count=len(registered_tokens))
            raise HTTPException(status_code=404, detail="Bot not found")
    except ValueError:
        logger.warning("webhook_bot_id_not_numeric", bot_id=bot_id)
        raise HTTPException(status_code=400, detail="Invalid bot_id format")

    logger.info("webhook_received_indexed", webhook_route="/webhook/{bot_id}", bot_id=bot_id)

    try:
        update = Update(**payload)
    except Exception as exc:
        logger.error("invalid_update_object", bot_token=bot_token[:20], error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid Telegram update")

    await route_update(bot_token, update)
    return {"status": "ok"}


@app.post("/webhook/bot{bot_token}")
async def receive_update_by_token_prefixed(bot_token: str, request: Request):
    """
    Webhook endpoint вида /webhook/bot{TOKEN} — удобный для setWebhook
    """
    try:
        payload = await request.json()
    except Exception as exc:
        logger.error("invalid_webhook_payload", error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    # Проверяем наличие токена среди зарегистрированных
    registered = bot_manager.get_registered_tokens()
    if bot_token not in registered:
        logger.warning("webhook_unknown_token_prefixed", webhook_route="/webhook/bot{token}")
        raise HTTPException(status_code=404, detail="Bot not found")

    try:
        update = Update(**payload)
    except Exception as exc:
        logger.error("invalid_update_object", bot_token=bot_token[:20], error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid Telegram update")

    await route_update(bot_token, update)
    return {"status": "ok"}


@app.post("/tg/{bot_token}")
async def receive_update_by_token(bot_token: str, request: Request):
    """
    Webhook endpoint вида /tg/{TOKEN} — соответствует описанию в документации проекта.
    """
    try:
        payload = await request.json()
    except Exception as exc:
        logger.error("invalid_webhook_payload", error=str(exc), exc_info=True)
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    registered = bot_manager.get_registered_tokens()
    if bot_token not in registered:
        logger.warning("webhook_unknown_token", webhook_route="/tg/{token}")
        raise HTTPException(status_code=404, detail="Bot not found")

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
