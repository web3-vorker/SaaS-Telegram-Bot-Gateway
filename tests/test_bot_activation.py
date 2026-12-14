from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from api.main import app
from bot.config.gateway_config import gateway_config
from bot.db.base import Base
from bot.db.models.telegram_bot import TelegramBot
from bot.db.session import get_session
from bot.bot_manager import BotInfo, BotManager
from bot.utils import api as api_utils


def mock_runtime_http(
    monkeypatch,
    statuses: list[int | Exception],
    on_request=None,
) -> list[tuple[str, dict]]:
    requests: list[tuple[str, dict]] = []

    class RuntimeResponse:
        def __init__(self, status_code: int, url: str) -> None:
            self.response = httpx.Response(
                status_code,
                request=httpx.Request("POST", url),
            )

        def raise_for_status(self) -> None:
            self.response.raise_for_status()

    class RuntimeClient:
        def __init__(self, **_kwargs) -> None:
            self.is_closed = False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            return None

        async def aclose(self) -> None:
            self.is_closed = True

        async def post(self, url: str, headers: dict):
            requests.append((url, headers))
            if on_request is not None:
                await on_request(url)
            result = statuses.pop(0) if statuses else 200
            if isinstance(result, Exception):
                raise result
            status_code = result
            return RuntimeResponse(status_code, url)

    monkeypatch.setattr("bot.services.bot_registry.httpx.AsyncClient", RuntimeClient)
    return requests


@pytest.mark.asyncio
async def test_runtime_start_refreshes_cached_business_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "bot.bot_manager.decrypt_secret",
        lambda value: value.removeprefix("encrypted:"),
    )
    manager = BotManager(
        config=SimpleNamespace(mode="polling", webhook_base_url=None)
    )
    cached = BotInfo(
        bot_token="bot-token",
        api_key="old-business-api-key",
        owner_tg_id=123,
        bot_tg_id=456,
    )
    manager._bots["bot-token"] = cached
    record = SimpleNamespace(
        bot_token_encrypted="encrypted:bot-token",
        api_key_encrypted="encrypted:new-business-api-key",
        owner_tg_id=123,
        bot_tg_id=456,
        bot_username="test_bot",
        timezone_offset_hours=3,
    )

    result = await manager.start_runtime_bot(record)

    assert result is cached
    assert manager.get_api_key("bot-token") == "new-business-api-key"


@pytest.mark.asyncio
async def test_activate_bot_accepts_numeric_telegram_id(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'gateway-activation.db'}"
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        session.add(
            TelegramBot(
                bot_tg_id=8250868508,
                bot_username="test_bot",
                bot_token_encrypted="encrypted-token",
                bot_token_fingerprint="test-fingerprint",
                api_key_encrypted="encrypted-api-key",
                owner_tg_id=123,
                status="pending",
            )
        )
        await session.commit()

    async def override_get_session():
        async with session_factory() as session:
            yield session

    runtime_statuses: list[tuple[str, str]] = []

    async def inspect_status(url: str) -> None:
        async with session_factory() as session:
            bot = await session.get(TelegramBot, 1)
            assert bot is not None
            runtime_statuses.append((url.rsplit("/", 1)[-1], bot.status))

    runtime_requests = mock_runtime_http(
        monkeypatch,
        [httpx.ConnectError("temporary runtime connection error"), 200, 200],
        on_request=inspect_status,
    )
    app.dependency_overrides[get_session] = override_get_session
    monkeypatch.setattr(gateway_config, "billing_service_key", "test-service-key")
    monkeypatch.setattr("bot.services.bot_registry.asyncio.sleep", AsyncMock())

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://gateway.test",
        ) as client:
            response = await client.post(
                "/internals/bots/activate",
                headers={"X-API-Key": "test-service-key"},
                json={"bot_tg_id": 8250868508},
            )
            assert response.status_code == 200
            assert response.json()["success"] is True
            async with session_factory() as session:
                bot = await session.get(TelegramBot, 1)
            assert bot is not None
            assert bot.status == "active"

            response = await client.post(
                "/internals/bots/deactivate",
                headers={"X-API-Key": "test-service-key"},
                json={"bot_tg_id": 8250868508},
            )
        assert response.status_code == 200
        assert response.json()["success"] is True
        assert [url.rsplit("/", 1)[-1] for url, _ in runtime_requests] == [
            "start",
            "start",
            "stop",
        ]
        assert runtime_statuses == [
            ("start", "active"),
            ("start", "active"),
            ("stop", "active"),
        ]
        async with session_factory() as session:
            bot = await session.get(TelegramBot, 1)
        assert bot is not None
        assert bot.status == "inactive"
    finally:
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()
        await api_utils.close_http_client()


@pytest.mark.asyncio
async def test_runtime_start_failure_marks_error_without_recursive_stop(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_requests = mock_runtime_http(monkeypatch, [503, 503, 503])
    monkeypatch.setattr(
        "bot.services.bot_registry.asyncio.sleep",
        AsyncMock(),
    )
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'gateway-runtime-failure.db'}"
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        session.add(
            TelegramBot(
                bot_tg_id=8250868508,
                bot_username="test_bot",
                bot_token_encrypted="encrypted-token",
                bot_token_fingerprint="test-fingerprint",
                api_key_encrypted="encrypted-api-key",
                owner_tg_id=123,
                status="pending",
            )
        )
        await session.commit()

    async def override_get_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    monkeypatch.setattr(gateway_config, "billing_service_key", "test-service-key")

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://gateway.test",
        ) as client:
            response = await client.post(
                "/internals/bots/activate",
                headers={"X-API-Key": "test-service-key"},
                json={"bot_tg_id": 8250868508},
            )

        assert response.status_code == 502
        assert response.json()["error"] == "bot_registration_failed"
        assert [url.rsplit("/", 1)[-1] for url, _ in runtime_requests] == [
            "start",
            "start",
            "start",
        ]
        async with session_factory() as session:
            bot = await session.get(TelegramBot, 1)
        assert bot is not None
        assert bot.status == "error"
        assert bot.last_error is not None
    finally:
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()
        await api_utils.close_http_client()


@pytest.mark.asyncio
async def test_runtime_stop_failure_keeps_bot_active_and_records_error(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'gateway-runtime-stop-failure.db'}"
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as session:
        session.add(
            TelegramBot(
                bot_tg_id=8250868508,
                bot_username="test_bot",
                bot_token_encrypted="encrypted-token",
                bot_token_fingerprint="test-fingerprint",
                api_key_encrypted="encrypted-api-key",
                owner_tg_id=123,
                status="active",
            )
        )
        await session.commit()

    async def override_get_session():
        async with session_factory() as session:
            yield session

    runtime_statuses: list[str] = []

    async def inspect_status(_url: str) -> None:
        async with session_factory() as session:
            bot = await session.get(TelegramBot, 1)
            assert bot is not None
            runtime_statuses.append(bot.status)

    runtime_requests = mock_runtime_http(
        monkeypatch,
        [503, 503, 503],
        on_request=inspect_status,
    )
    monkeypatch.setattr("bot.services.bot_registry.asyncio.sleep", AsyncMock())
    app.dependency_overrides[get_session] = override_get_session
    monkeypatch.setattr(gateway_config, "billing_service_key", "test-service-key")

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://gateway.test",
        ) as client:
            response = await client.post(
                "/internals/bots/deactivate",
                headers={"X-API-Key": "test-service-key"},
                json={"bot_tg_id": 8250868508},
            )

        assert response.status_code == 502
        assert response.json()["error"] == "bot_registration_failed"
        assert [url.rsplit("/", 1)[-1] for url, _ in runtime_requests] == [
            "stop",
            "stop",
            "stop",
        ]
        assert runtime_statuses == ["active", "active", "active"]
        async with session_factory() as session:
            bot = await session.get(TelegramBot, 1)
        assert bot is not None
        assert bot.status == "active"
        assert bot.last_error is not None
    finally:
        app.dependency_overrides.pop(get_session, None)
        await engine.dispose()
        await api_utils.close_http_client()
