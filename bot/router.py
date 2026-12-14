from aiogram import Dispatcher
from aiogram.types import Update
from aiogram.dispatcher.event.bases import CancelHandler
from bot.bot_manager import bot_manager
from bot.utils.logger import logger
from bot.utils.logger import token_fingerprint
from bot.init_bot import dp
from bot.utils.context import (
    current_api_key,
    current_bot_token,
    current_owner_tg_id,
    current_timezone_offset,
)


async def route_update(bot_token: str, update: Update) -> None:
    """Передать update в общий Dispatcher с контекстом бота."""
    if bot_token not in bot_manager.get_registered_tokens():
        raise ValueError(f"Unknown bot token: {bot_token}")

    api_key = bot_manager.get_api_key(bot_token)
    owner_tg_id = bot_manager.get_owner_tg_id(bot_token)
    timezone_offset = bot_manager.get_timezone_offset(bot_token)
    bot = await bot_manager.get_bot(bot_token)

    widget_query = (update.model_extra or {}).get("widget_query")
    if widget_query is not None:
        from bot.handlers.widgets import handle_widget_query

        context_tokens = (
            current_bot_token.set(bot_token),
            current_api_key.set(api_key),
            current_owner_tg_id.set(owner_tg_id),
            current_timezone_offset.set(timezone_offset),
        )
        try:
            await handle_widget_query(bot, widget_query)
        finally:
            current_timezone_offset.reset(context_tokens[3])
            current_owner_tg_id.reset(context_tokens[2])
            current_api_key.reset(context_tokens[1])
            current_bot_token.reset(context_tokens[0])
        return

    try:
        await dp.feed_update(
            bot,
            update,
            bot_token=bot_token,
            api_key=api_key,
            owner_tg_id=owner_tg_id,
            timezone_offset=timezone_offset,
        )
    except CancelHandler:
        logger.info("update_cancelled", bot_token_hash=token_fingerprint(bot_token), update_id=update.update_id)
