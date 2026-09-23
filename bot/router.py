from aiogram import Dispatcher
from aiogram.types import Update
from aiogram.dispatcher.event.bases import CancelHandler
from bot.bot_manager import bot_manager
from bot.utils.logger import logger
from bot.utils.logger import token_fingerprint
from bot.init_bot import dp


async def route_update(bot_token: str, update: Update) -> None:
    """Передать update в общий Dispatcher с контекстом бота."""
    if bot_token not in bot_manager.get_registered_tokens():
        raise ValueError(f"Unknown bot token: {bot_token}")

    api_key = bot_manager.get_api_key(bot_token)
    owner_tg_id = bot_manager.get_owner_tg_id(bot_token)
    bot = await bot_manager.get_bot(bot_token)

    try:
        await dp.feed_update(bot, update, bot_token=bot_token, api_key=api_key, owner_tg_id=owner_tg_id)
    except CancelHandler:
        logger.info("update_cancelled", bot_token_hash=token_fingerprint(bot_token), update_id=update.update_id)
