import secrets

from fastapi import APIRouter, FastAPI, Header, HTTPException

from bot.bot_manager import bot_manager
from bot.config.gateway_config import gateway_config
from bot.db.session import SessionFactory
from bot.repository.telegram_repository import TelegramBotRepository
from bot.utils.security import decrypt_secret


runtime_router = APIRouter()
app = FastAPI(title="Gateway Runtime Control API")


@runtime_router.post("/internal/runtime/bots/{bot_tg_id}/start")
async def start_runtime_bot(
    bot_tg_id: int,
    x_gateway_internal_key: str | None = Header(default=None),
) -> dict:
    if not secrets.compare_digest(x_gateway_internal_key, gateway_config.internal_api_key):
        raise HTTPException(status_code=401, detail="Unauthorized")

    async with SessionFactory() as session:
        repository = TelegramBotRepository(session)
        bot_record = await repository.get_by_tg_id(bot_tg_id)

    if bot_record is None:
        raise HTTPException(status_code=404, detail="Bot not found")
    if bot_record.status not in {"active", "error"}:
        raise HTTPException(status_code=409, detail="Bot is not active")

    bot_info = await bot_manager.start_runtime_bot(bot_record)
    if bot_record.status == "error":
        bot_record.status = "active"
        bot_record.last_error = None
        async with SessionFactory() as session:
            repository = TelegramBotRepository(session)
            stored = await repository.get_by_tg_id(bot_tg_id)
            if stored is not None:
                stored.status = "active"
                stored.last_error = None
                await session.commit()
    return {
        "success": True,
        "bot_tg_id": bot_info.bot_tg_id,
        "status": "running",
    }


@runtime_router.post("/internal/runtime/bots/{bot_tg_id}/stop")
async def stop_runtime_bot(
    bot_tg_id: int,
    x_gateway_internal_key: str | None = Header(default=None),
) -> dict:
    if not secrets.compare_digest(x_gateway_internal_key, gateway_config.internal_api_key):
        raise HTTPException(status_code=401, detail="Unauthorized")

    async with SessionFactory() as session:
        repository = TelegramBotRepository(session)
        bot_record = await repository.get_by_tg_id(bot_tg_id)

    if bot_record is None:
        raise HTTPException(status_code=404, detail="Bot not found")

    await bot_manager.unregister_runtime_bot(
        decrypt_secret(bot_record.bot_token_encrypted)
    )
    return {"success": True, "bot_tg_id": bot_tg_id, "status": "stopped"}


app.include_router(runtime_router)
