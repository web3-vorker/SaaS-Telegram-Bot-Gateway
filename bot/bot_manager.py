import asyncio
from dataclasses import dataclass
from typing import Dict, Optional
from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config.gateway_config import GatewayConfig, gateway_config
from bot.services.bot_registry import BotRegistryService
from bot.utils.logger import logger, token_fingerprint
from bot.utils.security import decrypt_secret
from api.errors.custom_exceptions import BotRegistrationError
from bot.db.models.telegram_bot import TelegramBot
from bot.widgets.api import ALLOWED_UPDATES


@dataclass
class BotInfo:
    bot_token: str
    api_key: str
    owner_tg_id: int | None = None
    bot_tg_id: int | None = None
    bot_username: str | None = None
    timezone_offset_hours: int | None = None
    bot: Optional[Bot] = None


class BotManager:
    def __init__(self, config: GatewayConfig = gateway_config):
        self.config = config
        self._bots: Dict[str, BotInfo] = {}
        self._polling_tasks: Dict[str, asyncio.Task] = {}
        self._polling_starter = None
        self._initialized = False
        logger.info("bot_manager_init")

    async def initialize(self, session: AsyncSession) -> None:
        """Load startable bot records from the Gateway database."""
        registry = BotRegistryService(session)

        active_bots = await registry.get_startable_bots()
        self._bots.clear()
        for record in active_bots:
            try:
                bot_token = decrypt_secret(record.bot_token_encrypted)
                api_key = decrypt_secret(record.api_key_encrypted)
            except (RuntimeError, ValueError) as exc:
                logger.error(
                    "bot_credentials_unavailable",
                    bot_tg_id=record.bot_tg_id,
                    error=str(exc),
                    exc_info=True,
                )
                continue

            self._bots[bot_token] = BotInfo(
                bot_token=bot_token,
                api_key=api_key,
                owner_tg_id=record.owner_tg_id,
                bot_tg_id=record.bot_tg_id,
                bot_username=record.bot_username,
                timezone_offset_hours=record.timezone_offset_hours,
            )
            logger.info(
                "bot_info_registered",
                bot_token_hash=token_fingerprint(bot_token),
                owner_tg_id=record.owner_tg_id,
                bot_tg_id=record.bot_tg_id,
            )
        self._initialized = True
        logger.info("bot_manager_initialized", bot_count=len(self._bots))


    def register_runtime_bot(self, bot_record: TelegramBot) -> BotInfo:
        bot_token = decrypt_secret(bot_record.bot_token_encrypted)
        existing = self._bots.get(bot_token)
        if existing is not None:
            existing.api_key = decrypt_secret(bot_record.api_key_encrypted)
            existing.owner_tg_id = bot_record.owner_tg_id
            existing.bot_tg_id = bot_record.bot_tg_id
            existing.bot_username = bot_record.bot_username
            existing.timezone_offset_hours = bot_record.timezone_offset_hours
            return existing

        bot_info = BotInfo(
            bot_token=bot_token,
            api_key=decrypt_secret(bot_record.api_key_encrypted),
            owner_tg_id=bot_record.owner_tg_id,
            bot_tg_id=bot_record.bot_tg_id,
            bot_username=bot_record.bot_username,
            timezone_offset_hours=bot_record.timezone_offset_hours,
        )

        self._bots[bot_info.bot_token] = bot_info

        return bot_info

    def configure_polling(self, polling_starter) -> None:
        self._polling_starter = polling_starter

    async def start_runtime_bot(self, bot_record: TelegramBot) -> BotInfo:
        bot_token = decrypt_secret(bot_record.bot_token_encrypted)
        bot_info = self.register_runtime_bot(bot_record)
        if self.config.mode == "webhook" and self.config.webhook_base_url:
            bot = await self.get_bot(bot_info.bot_token)
            try:
                await bot.set_webhook(
                    url=f"{self.config.webhook_base_url.rstrip('/')}/webhook/{bot_info.bot_tg_id}",
                    allowed_updates=ALLOWED_UPDATES,
                )
            except Exception as exc:
                await self.unregister_runtime_bot(bot_info.bot_token)
                raise BotRegistrationError(details="Unable to configure Telegram webhook") from exc
        if self._polling_starter is not None and bot_info.bot_token not in self._polling_tasks:
            task = asyncio.create_task(self._polling_starter(bot_info))
            self._polling_tasks[bot_info.bot_token] = task
            task.add_done_callback(
                lambda completed: self._polling_tasks.pop(bot_info.bot_token, None)
            )
        return bot_info

    async def start_registered_bots(self) -> None:
        if self._polling_starter is None:
            return
        for bot_info in list(self._bots.values()):
            if bot_info.bot_token not in self._polling_tasks:
                task = asyncio.create_task(self._polling_starter(bot_info))
                self._polling_tasks[bot_info.bot_token] = task
                task.add_done_callback(
                    lambda completed, token=bot_info.bot_token: self._polling_tasks.pop(token, None)
                )

    async def wait_for_polling(self) -> None:
        if self._polling_tasks:
            await asyncio.gather(*self._polling_tasks.values(), return_exceptions=True)

    async def unregister_runtime_bot(self, bot_token: str) -> None:
        task = self._polling_tasks.pop(bot_token, None)
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        info = self._bots.pop(bot_token, None)
        if info is not None and info.bot is not None:
            await info.bot.session.close()

    def get_registered_tokens(self) -> list[str]:
        return list(self._bots.keys())

    def get_token_by_tg_id(self, bot_tg_id: int) -> str | None:
        for bot_info in self._bots.values():
            if bot_info.bot_tg_id == bot_tg_id:
                return bot_info.bot_token
        return None


    def get_bot_info(self, bot_token: str) -> BotInfo:
        if bot_token not in self._bots:
            raise ValueError(f"Unknown bot token: {bot_token}")
        return self._bots[bot_token]

    async def get_bot(self, bot_token: str) -> Bot:
        info = self.get_bot_info(bot_token)
        if info.bot is None:
            logger.info("create_bot_instance", bot_token_hash=token_fingerprint(bot_token))
            info.bot = Bot(token=bot_token)
        return info.bot


    async def get_bots(self) -> list[Bot]:
        bots = []
        for bot_token in self.get_registered_tokens():
            try:
                bot = await self.get_bot(bot_token)
                bots.append(bot)
                logger.info("bot_created_successfully", bot_token_hash=token_fingerprint(bot_token))
            except Exception as e:
                logger.error("failed_to_create_bot", bot_token_hash=token_fingerprint(bot_token), error=str(e), exc_info=True)
        return bots


    def get_api_key(self, bot_token: str) -> str:
        return self.get_bot_info(bot_token).api_key


    def get_owner_tg_id(self, bot_token: str) -> int | None:
        return self.get_bot_info(bot_token).owner_tg_id

    def get_timezone_offset(self, bot_token: str) -> int | None:
        return self.get_bot_info(bot_token).timezone_offset_hours


    async def close_all(self) -> None:
        tasks = list(self._polling_tasks.values())
        self._polling_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        for token, info in self._bots.items():
            if info.bot is not None:
                try:
                    await info.bot.session.close()
                    logger.info("closed_bot_session", bot_token_hash=token_fingerprint(token))
                except Exception as exc:
                    logger.error("failed_closing_bot_session", bot_token_hash=token_fingerprint(token), error=str(exc), exc_info=True)


bot_manager = BotManager()
