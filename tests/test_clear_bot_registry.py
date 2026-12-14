import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bot.db.base import Base
from bot.db.models.telegram_bot import TelegramBot
from scripts.clear_bot_registry import clear_bot_registry


@pytest_asyncio.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'gateway-test.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def add_bot(session_factory, bot_tg_id: int) -> None:
    async with session_factory() as session:
        session.add(
            TelegramBot(
                bot_tg_id=bot_tg_id,
                bot_token_encrypted="encrypted-token",
                bot_token_fingerprint=f"fingerprint-{bot_tg_id}",
                api_key_encrypted="encrypted-api-key",
                status="active",
            )
        )
        await session.commit()


async def count_bots(session_factory) -> int:
    async with session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(TelegramBot))
        return count or 0


@pytest.mark.asyncio
async def test_dry_run_does_not_delete_bot_records(session_factory) -> None:
    await add_bot(session_factory, 123)
    await add_bot(session_factory, 456)

    count = await clear_bot_registry(
        execute=False,
        confirmed=False,
        session_factory=session_factory,
    )

    assert count == 2
    assert await count_bots(session_factory) == 2


@pytest.mark.asyncio
async def test_confirmed_execution_deletes_all_bot_records(session_factory) -> None:
    await add_bot(session_factory, 123)
    await add_bot(session_factory, 456)

    count = await clear_bot_registry(
        execute=True,
        confirmed=True,
        session_factory=session_factory,
    )

    assert count == 2
    assert await count_bots(session_factory) == 0


@pytest.mark.asyncio
async def test_execution_without_confirmation_is_rejected(session_factory) -> None:
    await add_bot(session_factory, 123)

    with pytest.raises(ValueError, match="explicit confirmation"):
        await clear_bot_registry(
            execute=True,
            confirmed=False,
            session_factory=session_factory,
        )

    assert await count_bots(session_factory) == 1
