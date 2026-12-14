from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from bot.handlers import admin as admin_handlers
from bot.states import AdminStates
from bot.ui import admin as admin_ui


class FakeCallback:
    def __init__(self):
        self.message = SimpleNamespace(
            message_id=501,
            chat=SimpleNamespace(id=42, type="private"),
        )
        self.from_user = SimpleNamespace(id=42, first_name="Owner")
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


@pytest.mark.asyncio
async def test_reminder_editor_loads_and_displays_backend_values(monkeypatch):
    callback = FakeCallback()
    state = FSMContext(
        storage=MemoryStorage(),
        key=StorageKey(bot_id=10, chat_id=42, user_id=42),
    )
    requests = []
    screens = []

    async def fake_api_request(method, endpoint, data=None, **_kwargs):
        requests.append((method, endpoint, data))
        return {
            "id": 8,
            "name": "Салон",
            "reminder_intervals_minutes": [1440, 120],
        }

    async def capture_screen(_message, screen):
        screens.append(screen)

    monkeypatch.setattr(admin_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(admin_handlers, "show", capture_screen)

    await admin_handlers.admin_edit_reminders(callback, state)

    saved = await state.get_data()
    assert requests == [("GET", "/admin/business/", None)]
    assert saved["selected_reminder_intervals"] == [1440, 120]
    assert await state.get_state() == AdminStates.update_business_reminders.state
    screen = screens[0]
    assert "1440 мин., 120 мин." in screen.text
    button_texts = [
        button.text
        for row in screen.markup.inline_keyboard
        for button in row
    ]
    assert "✓ За 24 часа" in button_texts
    assert "✓ За 2 часа" in button_texts
    assert "За 1 час" in button_texts


def test_reminder_editor_preserves_unrecognized_saved_values():
    screen = admin_ui.reminder_intervals_screen([2880, 120])

    assert "2 880 мин." not in screen.text
    assert "2880 мин." in screen.text
    assert "Неизвестные Gateway интервалы сохранятся" in screen.text


@pytest.mark.asyncio
async def test_business_client_telegram_ids_are_fetched_in_bounded_pages(monkeypatch):
    requests = []

    async def fake_api_request(method, endpoint, data=None, params=None):
        requests.append((method, endpoint, params))
        if params["offset"] == 0:
            return {"telegram_ids": list(range(1, 501)), "total": 501}
        return {"telegram_ids": [501], "total": 501}

    monkeypatch.setattr(admin_handlers, "api_request", fake_api_request)

    ids = await admin_handlers._business_client_telegram_ids()

    assert ids == list(range(1, 502))
    assert requests == [
        ("GET", "/admin/business/clients/telegram-ids/", {"limit": 500, "offset": 0}),
        ("GET", "/admin/business/clients/telegram-ids/", {"limit": 500, "offset": 500}),
    ]


@pytest.mark.asyncio
async def test_broadcast_preview_reads_only_recipient_count(monkeypatch):
    requests = []

    async def fake_api_request(method, endpoint, data=None, params=None):
        requests.append((method, endpoint, params))
        return {"telegram_ids": [11], "total": 1200, "limit": 1, "offset": 0}

    monkeypatch.setattr(admin_handlers, "api_request", fake_api_request)

    assert await admin_handlers._business_client_telegram_total() == 1200
    assert requests == [
        ("GET", "/admin/business/clients/telegram-ids/", {"limit": 1, "offset": 0})
    ]


@pytest.mark.asyncio
async def test_broadcast_sends_plain_text_to_each_customer():
    class FakeBot:
        def __init__(self):
            self.messages = []

        async def send_message(self, **kwargs):
            self.messages.append(kwargs)

    bot = FakeBot()

    sent, failed = await admin_handlers._send_broadcast(bot, [11, 12], "<hello>")

    assert (sent, failed) == (2, 0)
    assert bot.messages == [
        {"chat_id": 11, "text": "<hello>", "parse_mode": None},
        {"chat_id": 12, "text": "<hello>", "parse_mode": None},
    ]


@pytest.mark.asyncio
async def test_broadcast_start_rejects_non_owner(monkeypatch):
    callback = FakeCallback()
    state = FSMContext(
        storage=MemoryStorage(),
        key=StorageKey(bot_id=10, chat_id=42, user_id=42),
    )
    api_called = False

    def not_owner(_user, _chat):
        return False

    async def forbidden_api(*_args, **_kwargs):
        nonlocal api_called
        api_called = True
        raise AssertionError("non-owner must not fetch recipient IDs")

    monkeypatch.setattr(admin_handlers, "_is_business_owner", not_owner)
    monkeypatch.setattr(admin_handlers, "api_request", forbidden_api)

    await admin_handlers.admin_broadcast_start(callback, state)

    assert callback.answers == [("Рассылка доступна только владельцу бизнеса.", {"show_alert": True})]
    assert api_called is False
    assert await state.get_state() is None
