import asyncio
import uvicorn
from aiogram.types import Update
from .init_bot import dp
from .bot_manager import bot_manager
from .utils.events import poll_events
from .services.analytics_reports import start_analytics_report_consumer
import bot.handlers.client  # noqa: F401
import bot.handlers.admin  # noqa: F401
import bot.handlers.staff  # noqa: F401
import bot.handlers.services  # noqa: F401
import bot.handlers.analytics  # noqa: F401
from .utils.logger import logger
from .db.session import SessionFactory, dispose_engine
from .runtime_api import app as runtime_app


async def poll_bot_updates(
    bot,
    bot_token: str,
    api_key: str,
    owner_tg_id: int | None,
    timezone_offset: int | None,
    bot_index: int,
):
    """
    Получает обновления от одного бота и передаёт их в dispatcher.
    Работает параллельно с другими ботами (не блокирует).
    """
    offset = 0
    logger.info("starting_bot_polling", bot_index=bot_index)

    try:
        while True:
            try:
                # Получаем обновления от Telegram (timeout_s чтобы не блокировать)
                updates = await bot.get_updates(offset=offset, timeout=30)

                if updates:
                    logger.info("got_updates", bot_index=bot_index, count=len(updates))
                    for update in updates:
                        offset = update.update_id + 1
                        # Передаём каждое обновление в dispatcher с контекстом
                        await dp.feed_update(
                            bot,
                            update,
                            bot_token=bot_token,
                            api_key=api_key,
                            owner_tg_id=owner_tg_id,
                            timezone_offset=timezone_offset,
                        )
                else:
                    # Если нет обновлений, небольшая задержка чтобы не молотить API
                    await asyncio.sleep(0.1)

            except asyncio.CancelledError:
                logger.info("polling_cancelled", bot_index=bot_index)
                raise
            except Exception as e:
                logger.error("polling_error", bot_index=bot_index, error=str(e), exc_info=True)
                await asyncio.sleep(1)  # Задержка перед переподключением

    except asyncio.CancelledError:
        logger.info("bot_polling_stopped", bot_index=bot_index)
        raise
    except Exception as e:
        logger.error("bot_polling_failed", bot_index=bot_index, error=str(e), exc_info=True)


async def main() -> None:
    async with SessionFactory() as session:
        await bot_manager.initialize(session)

    async def start_polling_for_info(bot_info):
        bot = await bot_manager.get_bot(bot_info.bot_token)
        await poll_bot_updates(
            bot,
            bot_token=bot_info.bot_token,
            api_key=bot_info.api_key,
            owner_tg_id=bot_info.owner_tg_id,
            timezone_offset=bot_info.timezone_offset_hours,
            bot_index=bot_info.bot_tg_id or 0,
        )

    bot_manager.configure_polling(start_polling_for_info)
    await bot_manager.start_registered_bots()
    logger.info("gateway_bots_loaded", count=len(bot_manager.get_registered_tokens()))

    runtime_server = uvicorn.Server(
        uvicorn.Config(
            runtime_app,
            host=bot_manager.config.runtime_host,
            port=bot_manager.config.runtime_port,
            log_level="warning",
        )
    )
    runtime_task = asyncio.create_task(runtime_server.serve())

    if not bot_manager.get_registered_tokens():
        raise RuntimeError("No bot tokens configured for Gateway")

    logger.info("gateway_starting", bot_count=len(bot_manager.get_registered_tokens()))

    # Запускаем polling событий из backend
    event_task = asyncio.create_task(poll_events(bot_manager))
    analytics_report_task = start_analytics_report_consumer(bot_manager)

    try:
        await bot_manager.wait_for_polling()
    except asyncio.CancelledError:
        logger.info("asyncio_gather_cancelled")
    except Exception as e:
        logger.error("asyncio_gather_error", error=str(e), exc_info=True)
    finally:
        runtime_server.should_exit = True
        await runtime_task
        # Останавливаем все задачи при выходе
        event_task.cancel()
        if analytics_report_task is not None:
            analytics_report_task.cancel()
            await asyncio.gather(analytics_report_task, return_exceptions=True)
        await bot_manager.close_all()
        await dispose_engine()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("gateway_stopped_by_user")
