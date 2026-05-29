from dataclasses import dataclass
from dotenv import load_dotenv
import os

load_dotenv()

@dataclass
class BotConfig:
    """Configuration for the Telegram bot"""

    telegram_bot_token: str | None = None
    api_key: str | None = None
    event_poll_interval: int = 30
    api_url: str | None = os.getenv("API_URL")
    admin_username: str | None = os.getenv("ADMIN_TG_USERNAME")
    owner_tg_id: int | None = int(os.getenv("OWNER_TG_ID")) if os.getenv("OWNER_TG_ID") else None
    utc_offset_hours: int = int(os.getenv("UTC_OFFSET_HOURS", "3"))
    
    @classmethod
    def from_env(cls) -> "BotConfig":
        """Create bot config from environment variables"""
        return cls(
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN"),
            api_key=os.getenv("BOT_API_KEY"),
            event_poll_interval=int(os.getenv("EVENT_POLL_INTERVAL", "30")),
        )


# Global bot config instance
bot_config = BotConfig.from_env()
