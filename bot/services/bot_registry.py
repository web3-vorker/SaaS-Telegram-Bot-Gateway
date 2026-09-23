from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramUnauthorizedError,
)
from aiogram.utils.token import TokenValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors.custom_exceptions import (
    BotAlreadyRegisteredError,
    BotRegistrationError,
    InvalidBotTokenError,
)
from bot.db.models.telegram_bot import TelegramBot
from bot.repository.telegram_repository import TelegramBotRepository


class BotRegistryService:
    """Database-backed registration and lookup service for Gateway bots."""

    def __init__(self, session: AsyncSession):
        self.repository = TelegramBotRepository(session)
        self.session = session


    async def get_active_bots(self) -> list[TelegramBot]:
        return await self.repository.get_active_bots()


    async def get_startable_bots(self) -> list[TelegramBot]:
        return await self.repository.get_startable_bots()


    async def register(
        self,
        bot_token: str,
        api_key: str,
        owner_tg_id: int,
        timezone_offset_hours: int | None = None,
    ) -> TelegramBot:
        if not bot_token or not api_key or owner_tg_id is None:
            raise BotRegistrationError("Bot token, API key and owner Telegram ID are required")

        bot = None
        try:
            bot = Bot(token=bot_token)
            bot_user = await bot.get_me()
        except (TokenValidationError, TelegramUnauthorizedError, TelegramBadRequest) as exc:
            raise InvalidBotTokenError() from exc
        except TelegramAPIError as exc:
            raise BotRegistrationError(details="Telegram API rejected bot validation") from exc
        except Exception as exc:
            raise BotRegistrationError(details="Unable to validate bot token") from exc
        finally:
            if bot:
                await bot.session.close()

        existing = await self.repository.get_by_token(bot_token)
        if existing:
            raise BotAlreadyRegisteredError(
                details={"bot_tg_id": existing.bot_tg_id}
            )

        try:
            record = await self.repository.create(
                bot_tg_id=bot_user.id,
                bot_username=bot_user.username,
                bot_token=bot_token,
                api_key=api_key,
                owner_tg_id=owner_tg_id,
                timezone_offset_hours=timezone_offset_hours,
            )
            await self.session.commit()
            return record
        except Exception:
            await self.session.rollback()
            raise

        try:
            bot = await self.repository.deactivate_bot(bot_token)
            await self.session.commit()
            return {"success": True, "message": f"Successfully deactivate bot with id {bot.bot_tg_id}"}
        except Exception:
            await self.session.rollback()
            raise

    async def mark_runtime_error(self, bot_tg_id: int, error: str) -> None:
        try:
            await self.repository.mark_runtime_error(bot_tg_id, error)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
