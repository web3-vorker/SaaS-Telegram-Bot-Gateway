from pydantic import Field

from api.schemas.base import Base

class BotRegistrySchema(Base):
    bot_tg_id: int | None = Field(None, description="Telegram Bot ID")
    bot_username: str | None = Field(None, description="Telegram Bot Username")
    bot_token: str = Field(..., description="Telegram Bot Token")
    api_key: str = Field(..., description="API Key for the bot")
    owner_tg_id: int = Field(..., description="Owner's Telegram ID")
    timezone_offset_hours: int | None = Field(None, description="Business UTC offset")
    status: str = Field("pending", description="Status of the bot (e.g., active, inactive)")
    last_error: str | None = Field(None, description="Last error message if any")
    created_at: str | None = Field(None, description="Creation timestamp")
    updated_at: str | None = Field(None, description="Last update timestamp")
    connected_at: str | None = Field(None, description="Last connection timestamp")