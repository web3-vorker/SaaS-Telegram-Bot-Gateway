from contextvars import ContextVar

current_bot_token: ContextVar[str | None] = ContextVar("current_bot_token", default=None)
current_api_key: ContextVar[str | None] = ContextVar("current_api_key", default=None)
current_owner_tg_id: ContextVar[int | None] = ContextVar("current_owner_tg_id", default=None)
current_timezone_offset: ContextVar[int | None] = ContextVar("current_timezone_offset", default=None)
