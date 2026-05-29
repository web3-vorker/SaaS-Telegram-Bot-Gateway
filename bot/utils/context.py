from contextvars import ContextVar
from contextlib import asynccontextmanager

current_bot_token: ContextVar[str | None] = ContextVar("current_bot_token", default=None)
current_api_key: ContextVar[str | None] = ContextVar("current_api_key", default=None)
current_owner_tg_id: ContextVar[int | None] = ContextVar("current_owner_tg_id", default=None)


@asynccontextmanager
async def bot_context(bot_token: str, api_key: str, owner_tg_id: int | None = None):
    """Context manager для текущего бота в Gateway."""
    token_token = current_bot_token.set(bot_token)
    api_token = current_api_key.set(api_key)
    owner_token = current_owner_tg_id.set(owner_tg_id)
    try:
        yield
    finally:
        current_bot_token.reset(token_token)
        current_api_key.reset(api_token)
        current_owner_tg_id.reset(owner_token)
