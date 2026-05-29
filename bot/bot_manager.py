from dataclasses import dataclass
from typing import Dict, Optional
from aiogram import Bot
from bot.config.gateway_config import GatewayConfig, gateway_config
from bot.utils.logger import logger, token_fingerprint


@dataclass
class BotInfo:
    bot_token: str
    api_key: str
    owner_tg_id: int | None = None
    bot: Optional[Bot] = None


class BotManager:
    def __init__(self, config: GatewayConfig = gateway_config):
        self.config = config
        self._bots: Dict[str, BotInfo] = {}
        logger.info("bot_manager_init", bot_token_map_size=len(config.bot_token_map))
        for token, api_key in config.bot_token_map.items():
            owner_tg_id = config.owner_tg_id_map.get(token)
            self._bots[token] = BotInfo(bot_token=token, api_key=api_key, owner_tg_id=owner_tg_id)
            logger.info("bot_info_registered", bot_token_hash=token_fingerprint(token), owner_tg_id=owner_tg_id)

    def get_registered_tokens(self) -> list[str]:
        return list(self._bots.keys())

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

    async def close_all(self) -> None:
        for token, info in self._bots.items():
            if info.bot is not None:
                try:
                    await info.bot.session.close()
                    logger.info("closed_bot_session", bot_token_hash=token_fingerprint(token))
                except Exception as exc:
                    logger.error("failed_closing_bot_session", bot_token_hash=token_fingerprint(token), error=str(exc), exc_info=True)


bot_manager = BotManager()
