from aiogram import Bot
from aiogram.types import ErrorEvent

from bot.utils.api import APIRequestError, SubscriptionInactiveError
from bot.utils.logger import logger


_ERROR_MESSAGES = {
    "RATE_LIMIT": "Превышен лимит запросов. Подождите несколько секунд и попробуйте снова.",
    "UNAUTHORIZED": "Не удалось подтвердить доступ к сервису.",
    "FORBIDDEN": "Доступ к этой функции временно ограничен.",
    "NOT_FOUND": "Запрошенные данные не найдены.",
    "SERVER_ERROR": "Сервис временно недоступен. Попробуйте позже.",
    "TIMEOUT": "Сервис отвечает слишком долго. Попробуйте позже.",
    "CONNECTION_ERROR": "Не удалось связаться с сервисом.",
    "CLIENT_ERROR": "Ошибка соединения с сервисом.",
    "API_ERROR": "Сервис вернул ошибку.",
    "UNEXPECTED_ERROR": "Произошла непредвиденная ошибка.",
}


def _error_text(exception: Exception) -> str:
    if isinstance(exception, SubscriptionInactiveError):
        return exception.message
    if isinstance(exception, APIRequestError):
        return _ERROR_MESSAGES.get(exception.code, _ERROR_MESSAGES["UNEXPECTED_ERROR"])
    return "Произошла ошибка. Попробуйте ещё раз."


def register_error_handlers(dp) -> None:
    async def handle_update_error(event: ErrorEvent, bot: Bot):
        exception = event.exception
        update = event.update
        message = getattr(update, "message", None)
        callback_query = getattr(update, "callback_query", None)
        target_message = message or getattr(callback_query, "message", None)
        text = _error_text(exception)
        error_code = getattr(exception, "code", type(exception).__name__)

        logger.error(
            "ERROR - %s: %s",
            error_code,
            text,
            extra={"update_id": getattr(update, "update_id", None)},
        )

        try:
            if callback_query is not None:
                if getattr(callback_query, "message", None) is not None:
                    await callback_query.answer(text, show_alert=True)
                else:
                    chat_id = getattr(getattr(callback_query, "from_user", None), "id", None)
                    if chat_id is not None:
                        await bot.send_message(chat_id=chat_id, text=text)
            elif target_message is not None:
                await target_message.answer(text)
            else:
                chat = getattr(update, "effective_chat", None) or getattr(update, "chat", None)
                chat_id = getattr(chat, "id", None)
                if chat_id is not None:
                    await bot.send_message(chat_id=chat_id, text=text)
        except Exception as notify_error:
            logger.error(
                "ERROR - NOTIFICATION_FAILED: %s",
                str(notify_error),
                extra={"update_id": getattr(update, "update_id", None)},
            )

        return True

    dp.errors.register(handle_update_error)
