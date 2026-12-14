from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from bot.handlers import admin as admin_handlers
from bot.utils import api as api_utils
from bot.utils.api import APIRequestError


@pytest.fixture(autouse=True)
def isolate_api_http_client(monkeypatch):
    monkeypatch.setattr(api_utils, "_http_client", None)


class FakeMessage:
    def __init__(self):
        self.message_id = 501
        self.chat = SimpleNamespace(id=42, type="private")
        self.documents = []

    async def answer_document(self, document, **kwargs):
        self.documents.append((document, kwargs))


class FakeCallback:
    def __init__(self, data: str):
        self.data = data
        self.message = FakeMessage()
        self.from_user = SimpleNamespace(id=42, first_name="Owner")
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


def _state() -> FSMContext:
    return FSMContext(
        storage=MemoryStorage(),
        key=StorageKey(bot_id=10, chat_id=42, user_id=42),
    )


@pytest.mark.asyncio
async def test_analytics_appointments_page_requests_the_expected_offset(monkeypatch):
    callback = FakeCallback("analytics_appointments_page:1")
    state = _state()
    await state.update_data(analytics_period_days=7)
    requests = []
    screens = []

    async def fake_api_request(method, endpoint, params=None, **_kwargs):
        requests.append((method, endpoint, params))
        return {
            "period": {"from_date": "2026-11-01", "to_date": "2026-11-07"},
            "status_counts": {"scheduled": 21},
            "popular_times": [],
            "total": 21,
            "limit": 10,
            "offset": 10,
            "items": [],
        }

    async def capture_screen(_message, screen):
        screens.append(screen)

    monkeypatch.setattr(admin_handlers, "_is_business_owner", lambda *_args: True)
    monkeypatch.setattr(admin_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(admin_handlers, "show", capture_screen)

    await admin_handlers.admin_analytics_appointments_page(callback, state)

    assert requests == [
        (
            "GET",
            "/admin/analytics/appointments/",
            {
                "from_date": admin_handlers._analytics_period_params(7)["from_date"],
                "to_date": admin_handlers._analytics_period_params(7)["to_date"],
                "limit": 10,
                "offset": 10,
            },
        )
    ]
    assert callback.answers == [(None, {})]
    callbacks = [
        button.callback_data
        for row in screens[0].markup.inline_keyboard
        for button in row
        if button.callback_data
    ]
    assert "analytics_appointments_page:0" in callbacks
    assert "analytics_appointments_page:2" in callbacks


@pytest.mark.asyncio
async def test_analytics_export_sends_csv_document_for_selected_period(monkeypatch):
    callback = FakeCallback("analytics_export")
    state = _state()
    await state.update_data(analytics_period_days=7)
    downloads = []
    screens = []

    async def fake_download(endpoint, params=None):
        downloads.append((endpoint, params))
        return b"\xef\xbb\xbfid,start_time\n"

    async def capture_screen(_message, screen):
        screens.append(screen)

    monkeypatch.setattr(admin_handlers, "_is_business_owner", lambda *_args: True)
    monkeypatch.setattr(admin_handlers, "api_download_file", fake_download)
    monkeypatch.setattr(admin_handlers, "show", capture_screen)

    await admin_handlers.admin_analytics_export(callback, state)

    period = admin_handlers._analytics_period_params(7)
    assert downloads == [("/admin/analytics/export/", period)]
    document, options = callback.message.documents[0]
    assert document.data == b"\xef\xbb\xbfid,start_time\n"
    assert document.filename == (
        f"appointments_{period['from_date']}_{period['to_date']}.csv"
    )
    assert options == {"caption": "Экспорт записей готов."}
    assert len(screens) == 1


@pytest.mark.asyncio
async def test_analytics_callbacks_reject_non_owner(monkeypatch):
    callback = FakeCallback("analytics_clients")
    api_called = False

    async def forbidden_api(*_args, **_kwargs):
        nonlocal api_called
        api_called = True
        raise AssertionError("non-owner must not request analytics")

    monkeypatch.setattr(admin_handlers, "_is_business_owner", lambda *_args: False)
    monkeypatch.setattr(admin_handlers, "api_request", forbidden_api)

    await admin_handlers.admin_analytics_clients(callback, _state())

    assert callback.answers == [
        ("Раздел доступен только владельцу бизнеса.", {"show_alert": True})
    ]
    assert api_called is False


def test_analytics_period_defaults_to_thirty_days():
    assert admin_handlers._analytics_period_days({}) == 30
    assert admin_handlers._analytics_period_days({"analytics_period_days": 14}) == 30
    assert admin_handlers._analytics_period_days({"analytics_period_days": 7}) == 7


@pytest.mark.asyncio
async def test_export_download_enforces_size_limit_and_sends_business_key(monkeypatch):
    class FakeContent:
        async def _chunks(self):
            yield b"1234"
            yield b"56"

        def iter_chunked(self, _size):
            return self._chunks()

    class FakeResponse:
        status = 200
        content_length = None
        content = FakeContent()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

    class FakeSession:
        def __init__(self):
            self.request = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def get(self, url, headers, params, **_kwargs):
            self.request = (url, headers, params)
            return FakeResponse()

    session = FakeSession()
    monkeypatch.setattr(api_utils, "MAX_TELEGRAM_DOCUMENT_BYTES", 5)
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **_kwargs: session)

    with pytest.raises(APIRequestError) as error:
        await api_utils.api_download_file(
            "/admin/analytics/export/",
            params={"from_date": "2026-11-01"},
            api_key="business-secret",
        )

    assert error.value.code == "EXPORT_TOO_LARGE"
    assert session.request[1] == {"X-API-Key": "business-secret"}
    assert session.request[2] == {"from_date": "2026-11-01"}
