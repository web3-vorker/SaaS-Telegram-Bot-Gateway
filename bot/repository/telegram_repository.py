from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors.custom_exceptions import (
    BotAlreadyRegisteredError,
    GatewayDatabaseError,
    BotNotFoundError,
)
from bot.db.models.telegram_bot import TelegramBot
from bot.utils.security import encrypt_secret, fingerprint_secret


class TelegramBotRepository:
    def __init__(self, session: AsyncSession):
        self.session = session


    async def get_active_bots(self) -> list[TelegramBot]:
        try:
            result = await self.session.execute(
                select(TelegramBot)
                .where(TelegramBot.status == "active")
                .order_by(TelegramBot.id)
            )
            return list(result.scalars().all())
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to load active bots") from exc

    async def get_startable_bots(self) -> list[TelegramBot]:
        try:
            result = await self.session.execute(
                select(TelegramBot)
                .where(TelegramBot.status.in_(("active", "error")))
                .order_by(TelegramBot.id)
            )
            return list(result.scalars().all())
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to load startable bots") from exc


    async def get_by_token(self, bot_token: str) -> TelegramBot | None:
        try:
            result = await self.session.execute(
                select(TelegramBot).where(
                    TelegramBot.bot_token_fingerprint == fingerprint_secret(bot_token)
                )
            )
            return result.scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to find bot by token") from exc


    async def get_by_tg_id(self, bot_tg_id: int) -> TelegramBot | None:
        try:
            result = await self.session.execute(
                select(TelegramBot).where(TelegramBot.bot_tg_id == bot_tg_id)
            )
            return result.scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to find bot by Telegram ID") from exc


    async def create(
        self,
        *,
        bot_tg_id: int,
        bot_username: str | None,
        bot_token: str,
        api_key: str,
        owner_tg_id: int,
        timezone_offset_hours: int | None = None,
    ) -> TelegramBot:
        bot = TelegramBot(
            bot_tg_id=bot_tg_id,
            bot_username=bot_username,
            bot_token_encrypted=encrypt_secret(bot_token),
            bot_token_fingerprint=fingerprint_secret(bot_token),
            api_key_encrypted=encrypt_secret(api_key),
            owner_tg_id=owner_tg_id,
            timezone_offset_hours=timezone_offset_hours,
            connected_at=datetime.now(timezone.utc),
        )
        self.session.add(bot)

        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise BotAlreadyRegisteredError() from exc
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to create bot registry record") from exc

        return bot


    async def activate_bot(
        self,
        bot_token: str | None,
        bot_tg_id: int | None,
    ) -> TelegramBot:
        try:
            bot = None

            if bot_token:
                bot = await self.get_by_token(bot_token)
            elif bot_tg_id:
                bot = await self.get_by_tg_id(bot_tg_id)

            if bot is None:
                raise BotNotFoundError("A bot with that token doesn't exist")

            if bot.status == "active":
                return bot

            bot.status = "active"
            return bot
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to activate bot") from exc


    async def deactivate_bot(
        self,
        bot_token: str | None,
        bot_tg_id: int | None,
    ) -> TelegramBot:
        try:
            bot = None

            if bot_token:
                bot = await self.get_by_token(bot_token)
            elif bot_tg_id:
                bot = await self.get_by_tg_id(bot_tg_id)

            if bot is None:
                raise BotNotFoundError("A bot with that token doesn't exist")

            if bot.status == "inactive":
                return bot

            bot.status = "inactive"
            return bot
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to deactivate bot") from exc


    async def delete_bot(
        self,
        bot: TelegramBot
    ) -> None:
        await self.session.delete(bot)


    async def mark_runtime_error(self, bot_tg_id: int, error: str) -> TelegramBot | None:
        try:
            result = await self.session.execute(
                select(TelegramBot).where(TelegramBot.bot_tg_id == bot_tg_id)
            )
            bot = result.scalar_one_or_none()
            if bot is not None:
                bot.status = "error"
                bot.last_error = error[:2000]
            return bot
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to save runtime error") from exc


    async def set_runtime_error(self, bot_tg_id: int, error: str) -> TelegramBot | None:
        try:
            result = await self.session.execute(
                select(TelegramBot).where(TelegramBot.bot_tg_id == bot_tg_id)
            )
            bot = result.scalar_one_or_none()
            if bot is not None:
                bot.last_error = error[:2000]
            return bot
        except SQLAlchemyError as exc:
            raise GatewayDatabaseError(details="Unable to save runtime error") from exc