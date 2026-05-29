import asyncio
from aiogram.types import Update
from .init_bot import dp
from .bot_manager import bot_manager
from .utils.events import poll_events
import bot.handlers.client  # noqa: F401
import bot.handlers.admin  # noqa: F401
import bot.handlers.staff  # noqa: F401
import bot.handlers.services  # noqa: F401
from .utils.logger import logger


async def poll_bot_updates(bot, bot_token: str, api_key: str, owner_tg_id: int | None, bot_index: int):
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
    bots = await bot_manager.get_bots()
    logger.info("gateway_bots_loaded", count=len(bots), bot_tokens=[bot.token[:20] for bot in bots])
    
    if not bots:
        raise RuntimeError("No bot tokens configured for Gateway")

    logger.info("gateway_starting", bot_count=len(bots))

    # Запускаем polling событий из backend
    event_task = asyncio.create_task(poll_events(bot_manager))
    
    # Создаём задачи polling для всех ботов одновременно
    polling_tasks = []
    for idx, bot in enumerate(bots):
        logger.info("creating_polling_task", bot_index=idx)
        try:
            task = asyncio.create_task(
                poll_bot_updates(
                    bot,
                    bot_token=bot.token,
                    api_key=bot_manager.get_api_key(bot.token),
                    owner_tg_id=bot_manager.get_owner_tg_id(bot.token),
                    bot_index=idx,
                )
            )
            polling_tasks.append(task)
            logger.info("polling_task_created", bot_index=idx)
        except Exception as e:
            logger.error("failed_to_create_polling_task", token=bot.token[:20], error=str(e), exc_info=True)
    
    logger.info("all_polling_tasks_created", count=len(polling_tasks))

    try:
        # Запускаем все polling'и одновременно
        results = await asyncio.gather(*polling_tasks, return_exceptions=True)
        for idx, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error("polling_task_failed", task_index=idx, error=str(result), exc_info=result)
    except asyncio.CancelledError:
        logger.info("asyncio_gather_cancelled")
    except Exception as e:
        logger.error("asyncio_gather_error", error=str(e), exc_info=True)
    finally:
        # Останавливаем все задачи при выходе
        event_task.cancel()
        for task in polling_tasks:
            if not task.done():
                task.cancel()
        await bot_manager.close_all()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("gateway_stopped_by_user")
