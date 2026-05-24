# Telegram бот для записи клиентов - точка входа

import asyncio
from bot.init_bot import create_bot, dp
from bot.utils.logger import logger
from bot.utils.events import poll_events

# Импортируем все хендлеры для регистрации
import bot.handlers.client
import bot.handlers.admin
import bot.handlers.staff
import bot.handlers.services


async def main():
    """Запуск бота"""
    bot = await create_bot()
    logger.info("Бот запущен...")

    # Запускаем опрос событий в фоне
    event_task = asyncio.create_task(poll_events(bot))
    
    try:
        await dp.start_polling(bot)
    finally:
        event_task.cancel()
        try:
            await event_task
        except asyncio.CancelledError:
            pass


if __name__ == "__main__":
    asyncio.run(main())
