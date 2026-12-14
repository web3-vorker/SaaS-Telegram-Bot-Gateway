import asyncio

import pytest

import bot.gateway as gateway


class FakeSessionContext:
    async def __aenter__(self):
        return object()

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class FakeSessionFactory:
    def __call__(self):
        return FakeSessionContext()


class FakeBotManager:
    config = type(
        "Config",
        (),
        {"runtime_host": "127.0.0.1", "runtime_port": 8002},
    )()

    def __init__(self):
        self.initialized = False
        self.polling_configured = False
        self.registered_bots_started = False
        self.closed = False

    async def initialize(self, session):
        self.initialized = True

    def configure_polling(self, polling_starter):
        self.polling_configured = True

    async def start_registered_bots(self):
        self.registered_bots_started = True

    def get_registered_tokens(self):
        return []

    async def wait_for_polling(self):
        raise AssertionError("polling should not be awaited without registered bots")

    async def close_all(self):
        self.closed = True


class FakeRuntimeServer:
    def __init__(self, config):
        self.should_exit = False
        self.started = asyncio.Event()
        self.stop = asyncio.Event()

    async def serve(self):
        self.started.set()
        await self.stop.wait()


@pytest.mark.asyncio
async def test_gateway_stays_running_without_registered_bots(monkeypatch):
    manager = FakeBotManager()
    server = FakeRuntimeServer(None)
    event_task_cancelled = asyncio.Event()

    async def wait_for_event_cancellation(bot_manager):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            event_task_cancelled.set()
            raise

    monkeypatch.setattr(gateway, "SessionFactory", FakeSessionFactory())
    monkeypatch.setattr(gateway, "bot_manager", manager)
    monkeypatch.setattr(gateway.uvicorn, "Config", lambda *args, **kwargs: None)
    monkeypatch.setattr(gateway.uvicorn, "Server", lambda config: server)
    monkeypatch.setattr(gateway, "dispose_engine", _noop)
    monkeypatch.setattr(gateway, "poll_events", wait_for_event_cancellation)

    task = asyncio.create_task(gateway.main())
    try:
        await asyncio.wait_for(server.started.wait(), timeout=1)
        await asyncio.sleep(0)

        assert not task.done()
        assert manager.initialized
        assert manager.polling_configured
        assert manager.registered_bots_started
    finally:
        server.stop.set()

    await asyncio.wait_for(task, timeout=1)
    await asyncio.wait_for(event_task_cancelled.wait(), timeout=1)
    assert server.should_exit
    assert manager.closed


async def _noop():
    return None
