from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.dispatcher.middlewares.base import BaseMiddleware
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from dotenv import load_dotenv
import os

from bot.bot_manager import bot_manager
from bot.config.gateway_config import gateway_config
from bot.utils.context import current_api_key, current_bot_token, current_owner_tg_id, current_timezone_offset
from bot.utils.logger import logger
from bot.handlers.errors import register_error_handlers

_env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
if os.path.exists(_env_path):
    load_dotenv(_env_path)
else:
    load_dotenv()

storage = None
if gateway_config.use_redis_storage:
    if gateway_config.redis_dsn:
        storage = RedisStorage.from_url(gateway_config.redis_dsn)
        logger.info("using_redis_storage", redis_dsn=gateway_config.redis_dsn)
    else:
        logger.warning("redis_storage_enabled_but_dsn_missing, falling_back_to_memory")

if storage is None:
    storage = MemoryStorage()


dp = Dispatcher(storage=storage)


class BotContextMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        bot_token = data.get("bot_token")
        api_key = data.get("api_key")
        owner_tg_id = data.get("owner_tg_id")
        timezone_offset = data.get("timezone_offset")

        if bot_token is None:
            bot = data.get("bot")
            bot_token = getattr(bot, "token", None) if bot is not None else None

        if api_key is None and bot_token is not None:
            try:
                api_key = bot_manager.get_api_key(bot_token)
            except Exception:
                api_key = None

        if owner_tg_id is None and bot_token is not None:
            try:
                owner_tg_id = bot_manager.get_owner_tg_id(bot_token)
            except Exception:
                owner_tg_id = None

        if timezone_offset is None and bot_token is not None:
            try:
                timezone_offset = bot_manager.get_timezone_offset(bot_token)
            except Exception:
                timezone_offset = None

        # Log the context for debugging without exposing secrets
        logger.info(
            "middleware_context_set",
            bot_token_present=bot_token is not None,
            api_key_present=api_key is not None,
            owner_tg_id_present=owner_tg_id is not None,
            event_type=type(event).__name__,
        )

        token_token = current_bot_token.set(bot_token)
        api_token = current_api_key.set(api_key)
        owner_token = current_owner_tg_id.set(owner_tg_id)
        timezone_token = current_timezone_offset.set(timezone_offset)
        try:
            return await handler(event, data)
        finally:
            current_bot_token.reset(token_token)
            current_api_key.reset(api_token)
            current_owner_tg_id.reset(owner_token)
            current_timezone_offset.reset(timezone_token)


dp.update.outer_middleware(BotContextMiddleware())
register_error_handlers(dp)


async def create_bot(token: str | None = None) -> Bot:
    """Создаёт экземпляр бота по токену."""
    if token is None:
        tokens = bot_manager.get_registered_tokens()
        token = tokens[0] if tokens else None
    if not token:
        raise ValueError("No active bot configured in Gateway database")
    return Bot(token=token)
