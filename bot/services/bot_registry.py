import asyncio
import os

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramUnauthorizedError,
)
from aiogram.utils.token import TokenValidationError
import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from api.errors.custom_exceptions import (
    BotAlreadyRegisteredError,
    BotNotFoundError,
    BotRegistrationError,
    InvalidBotTokenError,
)
from bot.db.models.telegram_bot import TelegramBot
from bot.repository.telegram_repository import TelegramBotRepository
from bot.utils.api import get_runtime_http_client
from bot.utils.security import decrypt_secret, encrypt_secret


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

        existing_bot = await self.repository.get_by_token(bot_token)
        if existing_bot:
            if existing_bot.owner_tg_id != owner_tg_id:
                raise BotAlreadyRegisteredError(
                    f"Bot with ID {existing_bot.bot_tg_id} is already registered to another owner"
                )

            api_key_changed = decrypt_secret(existing_bot.api_key_encrypted) != api_key
            if api_key_changed:
                existing_bot.api_key_encrypted = encrypt_secret(api_key)
                await self.session.commit()

                if existing_bot.status == "active":
                    runtime_url = os.getenv(
                        "GATEWAY_RUNTIME_URL", "http://127.0.0.1:8002"
                    ).rstrip("/")
                    runtime_key = os.getenv("GATEWAY_INTERNAL_API_KEY")
                    if not runtime_key:
                        raise BotRegistrationError(
                            "GATEWAY_INTERNAL_API_KEY is not set; "
                            "cannot refresh the active bot credentials"
                        )
                    runtime_error = await self._call_runtime(
                        f"{runtime_url}/internal/runtime/bots/"
                        f"{existing_bot.bot_tg_id}/start",
                        runtime_key,
                    )
                    if runtime_error is not None:
                        raise BotRegistrationError(
                            details=(
                                "Business API key was updated in the registry, "
                                f"but the active bot runtime could not be refreshed: "
                                f"{runtime_error}"
                            )
                        )

            if existing_bot.status == "active":
                raise BotAlreadyRegisteredError(
                    f"Bot with ID {existing_bot.bot_tg_id} is already registered and active"
                )

            return existing_bot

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


    async def activate_bot(
        self,
        bot_token: str | None,
        bot_tg_id: int | None,
    ):
        runtime_url = os.getenv("GATEWAY_RUNTIME_URL", "http://127.0.0.1:8002").rstrip("/")
        runtime_key = os.getenv("GATEWAY_INTERNAL_API_KEY")
        if not runtime_key:
            raise RuntimeError("GATEWAY_INTERNAL_API_KEY is not set")

        bot = await self.repository.activate_bot(bot_token, bot_tg_id)
        await self.session.commit()

        runtime_error = await self._call_runtime(
            f"{runtime_url}/internal/runtime/bots/{bot.bot_tg_id}/start",
            runtime_key,
        )
        if runtime_error is not None:
            await self.mark_runtime_error(bot.bot_tg_id, runtime_error)
            raise BotRegistrationError(
                details=f"Failed to start runtime for bot with id {bot.bot_tg_id}: {runtime_error}"
            )

        return {"success": True, "message": f"Successfully activate bot with id {bot.bot_tg_id}"}



    async def deactivate_bot(
        self,
        bot_token: str | None,
        bot_tg_id: int | None,
    ):
        runtime_url = os.getenv("GATEWAY_RUNTIME_URL", "http://127.0.0.1:8002").rstrip("/")
        runtime_key = os.getenv("GATEWAY_INTERNAL_API_KEY")
        if not runtime_key:
            raise RuntimeError("GATEWAY_INTERNAL_API_KEY is not set")

        if bot_token:
            bot = await self.repository.get_by_token(bot_token)
        elif bot_tg_id:
            bot = await self.repository.get_by_tg_id(bot_tg_id)
        else:
            bot = None
        if bot is None:
            raise BotNotFoundError("A bot with that token doesn't exist")
        await self.session.commit()

        runtime_error = await self._call_runtime(
            f"{runtime_url}/internal/runtime/bots/{bot.bot_tg_id}/stop",
            runtime_key,
        )
        if runtime_error is not None:
            await self.repository.set_runtime_error(bot.bot_tg_id, runtime_error)
            await self.session.commit()
            raise BotRegistrationError(
                details=f"Failed to stop runtime for bot with id {bot.bot_tg_id}: {runtime_error}"
            )

        await self.repository.deactivate_bot(bot_token, bot_tg_id)
        await self.session.commit()
        return {"success": True, "message": f"Successfully deactivate bot with id {bot.bot_tg_id}"}


    async def delete_bot(
        self,
        bot_token: str | None,
        bot_tg_id: int | None,
    ) -> dict:
        if bot_token:
            bot = await self.repository.get_by_token(bot_token)
        elif bot_tg_id:
            bot = await self.repository.get_by_tg_id(bot_tg_id)
        else:
            bot = None
        if bot is None:
            raise BotNotFoundError("A bot with that token doesn't exist")

        await self.repository.delete_bot(bot)
        await self.session.commit()

        return {"success": True, "message": f"Successfully delete bot with id {bot.bot_tg_id}"}

    async def _call_runtime(self, url: str, runtime_key: str) -> str | None:
        retryable_statuses = {429, 502, 503, 504}
        last_error: str | None = None

        client = get_runtime_http_client()
        for attempt in range(3):
            try:
                response = await client.post(
                    url,
                    headers={"X-Gateway-Internal-Key": runtime_key},
                )
                response.raise_for_status()
                return None
            except httpx.RequestError as exc:
                last_error = str(exc)
            except httpx.HTTPStatusError as exc:
                last_error = str(exc)
                if exc.response.status_code not in retryable_statuses:
                    return last_error

            if attempt < 2:
                await asyncio.sleep(2 ** attempt)

        return last_error


    async def mark_runtime_error(self, bot_tg_id: int, error: str) -> None:
        try:
            await self.repository.mark_runtime_error(bot_tg_id, error)
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
