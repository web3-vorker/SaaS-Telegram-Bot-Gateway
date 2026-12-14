from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from api.main import app
from bot.config.gateway_config import gateway_config
from bot.db.base import Base
from bot.db.models.telegram_bot import TelegramBot
from bot.db.session import get_session
from bot.utils.security import decrypt_secret


class FakeTelegramBot:
    def __init__(self, token: str) -> None:
        self.token = token
        self.session = SimpleNamespace(close=self._close)

    async def _close(self) -> None:
        return None

    async def get_me(self) -> SimpleNamespace:
        return SimpleNamespace(id=8250868508, username="test_bot")


@pytest_asyncio.fixture
async def gateway_session_factory(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'gateway-registration.db'}"
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_same_owner_pending_registration_is_idempotent(
    gateway_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "123456:fake-test-token"
    monkeypatch.setenv("GATEWAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("bot.services.bot_registry.Bot", FakeTelegramBot)
    refresh_runtime = AsyncMock(return_value=None)
    monkeypatch.setattr(
        "bot.services.bot_registry.BotRegistryService._call_runtime",
        refresh_runtime,
    )
    monkeypatch.setenv("GATEWAY_INTERNAL_API_KEY", "test-runtime-key")
    monkeypatch.setattr(gateway_config, "billing_service_key", "test-service-key")

    async def override_get_session():
        async with gateway_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://gateway.test",
        ) as client:
            payload = {
                "bot_token": token,
                "api_key": "test-business-api-key",
                "owner_tg_id": 123456789,
            }
            first = await client.post(
                "/internals/bots/registry",
                headers={"X-API-Key": "test-service-key"},
                json=payload,
            )
            second = await client.post(
                "/internals/bots/registry",
                headers={"X-API-Key": "test-service-key"},
                json=payload,
            )
            updated_payload = {
                **payload,
                "api_key": "rotated-test-business-api-key",
            }
            updated = await client.post(
                "/internals/bots/registry",
                headers={"X-API-Key": "test-service-key"},
                json=updated_payload,
            )
            async with gateway_session_factory() as session:
                registered_bot = await session.scalar(select(TelegramBot))
                assert registered_bot is not None
                registered_bot.status = "active"
                await session.commit()
            active_conflict = await client.post(
                "/internals/bots/registry",
                headers={"X-API-Key": "test-service-key"},
                json={
                    **updated_payload,
                    "api_key": "latest-test-business-api-key",
                },
            )

        assert first.status_code == second.status_code == 200
        assert updated.status_code == 200
        assert active_conflict.status_code == 409
        refresh_runtime.assert_awaited_once_with(
            "http://127.0.0.1:8002/internal/runtime/bots/8250868508/start",
            "test-runtime-key",
        )
        assert first.json()["bot_tg_id"] == second.json()["bot_tg_id"] == 8250868508
        assert first.json()["bot_username"] == "test_bot"
        assert second.json()["bot_username"] == "test_bot"
        assert first.json()["runtime_started"] is False
        assert token not in first.text
        assert token not in second.text
        async with gateway_session_factory() as session:
            count = await session.scalar(
                select(func.count()).select_from(TelegramBot)
            )
        assert count == 1
        async with gateway_session_factory() as session:
            registered_bot = await session.scalar(select(TelegramBot))
            assert registered_bot is not None
            assert decrypt_secret(registered_bot.api_key_encrypted) == (
                "latest-test-business-api-key"
            )
    finally:
        app.dependency_overrides.pop(get_session, None)


@pytest.mark.asyncio
async def test_registration_conflict_for_another_owner_does_not_create_duplicate(
    gateway_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = "123456:fake-test-token"
    monkeypatch.setenv("GATEWAY_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("bot.services.bot_registry.Bot", FakeTelegramBot)
    monkeypatch.setattr(gateway_config, "billing_service_key", "test-service-key")

    async def override_get_session():
        async with gateway_session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://gateway.test",
        ) as client:
            first = await client.post(
                "/internals/bots/registry",
                headers={"X-API-Key": "test-service-key"},
                json={
                    "bot_token": token,
                    "api_key": "test-business-api-key",
                    "owner_tg_id": 123456789,
                },
            )
            conflicting = await client.post(
                "/internals/bots/registry",
                headers={"X-API-Key": "test-service-key"},
                json={
                    "bot_token": token,
                    "api_key": "test-business-api-key",
                    "owner_tg_id": 987654321,
                },
            )

        assert first.status_code == 200
        assert conflicting.status_code == 409
        assert conflicting.json()["error"] == "bot_already_registered"
        async with gateway_session_factory() as session:
            count = await session.scalar(
                select(func.count()).select_from(TelegramBot)
            )
        assert count == 1
        assert token not in conflicting.text
    finally:
        app.dependency_overrides.pop(get_session, None)
