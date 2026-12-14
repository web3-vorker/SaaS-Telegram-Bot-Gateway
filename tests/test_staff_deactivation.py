from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from bot.handlers import client as client_handlers
from bot.handlers import staff as staff_handlers
from bot.states import BookingStates
from bot.ui import admin as admin_ui
from bot.ui import client as client_ui
from bot.utils import events as event_utils
from bot.utils.context import current_owner_tg_id


class FakeMessage:
    def __init__(self):
        self.message_id = 101
        self.chat = SimpleNamespace(id=42, type="private")
        self.screens = []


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


def _preview(staff_id: int, from_date: str, until: str | None, permanent: bool) -> dict:
    return {
        "staff_id": staff_id,
        "name": "Alex",
        "inactive_from": from_date,
        "inactive_until": until,
        "permanent": permanent,
        "appointments": [{
            "id": 8,
            "client_id": 9,
            "client_tg_id": 42,
            "client_name": "Client",
            "service_id": 3,
            "service_name": "Haircut",
            "start_time": "2026-11-25T10:00:00",
        }],
        "services_to_deactivate": [{"id": 3, "name": "Haircut"}],
    }


def test_client_staff_selection_filter_does_not_match_admin_leave_callbacks():
    handler = next(
        handler
        for handler in client_handlers.dp.callback_query.handlers
        if handler.callback is client_handlers.process_staff_selection
    )
    callback_filter = handler.filters[0].magic

    assert callback_filter.resolve(SimpleNamespace(data="staff_leave_start:5")) is None
    assert callback_filter.resolve(SimpleNamespace(data="staff_5")).group(0) == "staff_5"


@pytest.mark.asyncio
async def test_missing_staff_leave_returns_to_admin_staff_list(monkeypatch):
    screens = []

    async def fake_api_request(*_args, **_kwargs):
        return []

    async def capture(_message, screen):
        screens.append(screen)

    monkeypatch.setattr(staff_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(staff_handlers, "show", capture)
    owner_token = current_owner_tg_id.set(42)
    try:
        await staff_handlers.admin_staff_leave_start(
            FakeCallback("staff_leave_start:5"),
            _state(),
        )
    finally:
        current_owner_tg_id.reset(owner_token)

    buttons = [
        button
        for row in screens[0].markup.inline_keyboard
        for button in row
    ]
    assert any(button.callback_data == "admin_manage_staffs" for button in buttons)


@pytest.mark.asyncio
async def test_leave_date_flow_previews_tenant_scoped_endpoint(monkeypatch):
    today = staff_handlers.local_now().date()
    start = today.isoformat()
    requests = []
    screens = []
    state = _state()

    async def fake_api_request(method, endpoint, data=None, params=None):
        requests.append((method, endpoint, data, params))
        if endpoint == "/admin/staffs/":
            return [{"id": 5, "name": "Alex", "is_active": True}]
        return _preview(5, start, None, False)

    async def capture(_message, screen):
        screens.append(screen)

    monkeypatch.setattr(staff_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(staff_handlers, "show", capture)
    owner_token = current_owner_tg_id.set(42)
    try:
        await staff_handlers.admin_staff_leave_start(FakeCallback("staff_leave_start:5"), state)
        await staff_handlers.admin_staff_leave_from_callback(
            FakeCallback(f"staff_leave_from:{start}"), state,
        )
        await staff_handlers.admin_staff_leave_until_callback(
            FakeCallback("staff_leave_until:none"), state,
        )
    finally:
        current_owner_tg_id.reset(owner_token)

    assert requests[1][1] == "/admin/staffs/5/deactivation-preview/"
    assert requests[1][3] == {
        "inactive_from": start,
        "permanent": "false",
    }
    assert "cancelled" not in screens[-1].text.lower()
    assert "будут отменены" in screens[-1].text
    assert any(
        button.callback_data == "staff_deactivate_confirm:5"
        for row in screens[-1].markup.inline_keyboard
        for button in row
    )
    assert await state.get_state() is None


@pytest.mark.asyncio
async def test_deactivation_confirmation_rechecks_preview_and_cancels_impacted_appointments(monkeypatch):
    start = staff_handlers.local_now().date().isoformat()
    expected_preview = _preview(5, start, None, True)
    requests = []
    screens = []
    state = _state()
    await state.update_data(
        staff_deactivation_id=5,
        staff_deactivation_from=start,
        staff_deactivation_until=None,
        staff_deactivation_permanent=True,
        staff_deactivation_preview=expected_preview,
    )

    async def fake_api_request(method, endpoint, data=None, params=None):
        requests.append((method, endpoint, data, params))
        if method == "GET":
            return expected_preview
        return {
            "staff": {"id": 5, "name": "Alex", "is_active": False},
            "cancelled_appointments": [8],
            "disabled_services": [3],
        }

    async def capture(_message, screen):
        screens.append(screen)

    monkeypatch.setattr(staff_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(staff_handlers, "show", capture)
    owner_token = current_owner_tg_id.set(42)
    try:
        await staff_handlers.admin_staff_deactivate_confirm(
            FakeCallback("staff_deactivate_confirm:5"), state,
        )
    finally:
        current_owner_tg_id.reset(owner_token)

    assert requests[0][1] == "/admin/staffs/5/deactivation-preview/"
    assert requests[1] == (
        "POST",
        "/admin/staffs/5/deactivate/",
        {
            "inactive_from": start,
            "inactive_until": None,
            "permanent": True,
            "cancel_appointments": True,
        },
        None,
    )
    assert "Сотрудник деактивирован" in screens[0].text


@pytest.mark.asyncio
async def test_rebooking_callback_starts_at_available_staff_selection(monkeypatch):
    callback = FakeCallback("rebook_service:3")
    state = _state()
    screens = []
    calls = []

    async def fake_api_request(method, endpoint, **_kwargs):
        calls.append(endpoint)
        if endpoint == "/api/v1/services/":
            return [{
                "id": 3,
                "name": "Haircut",
                "price": 20,
                "duration_minutes": 30,
                "is_active": True,
            }]
        return [
            {"id": 4, "name": "Active", "is_active": True},
            {"id": 5, "name": "Away", "is_active": True, "inactive_from": "2026-11-21"},
            {"id": 6, "name": "Dismissed", "is_active": False},
        ]

    async def capture(_message, screen):
        screens.append(screen)

    monkeypatch.setattr(client_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(client_handlers, "show", capture)

    await client_handlers.callback_rebook_service(callback, state)

    saved = await state.get_data()
    assert calls == ["/api/v1/services/", "/api/v1/services/3/staffs/"]
    assert saved["service_id"] == 3
    assert saved["staff_records"] == {"4": {"id": 4, "name": "Active", "is_active": True}}
    assert await state.get_state() == BookingStates.choosing_staff.state
    assert "Выберите мастера" in screens[0].text


@pytest.mark.asyncio
async def test_staff_unavailable_event_notifies_client_with_same_service_rebooking_button(monkeypatch):
    class FakeBot:
        id = 987

        def __init__(self):
            self.messages = []

        async def send_message(self, **kwargs):
            self.messages.append(kwargs)

    bot = FakeBot()
    calls = []

    async def fake_api_request(method, endpoint, api_key=None):
        calls.append((method, endpoint, api_key))
        return {}

    monkeypatch.setattr(event_utils, "api_request", fake_api_request)
    event = {
        "id": 71,
        "type": "staff_unavailable_appointment",
        "payload": {
            "client_tg_id": 42,
            "service_id": 3,
            "service_name": "Haircut",
            "staff_name": "Alex",
            "start_time": "2026-11-25T10:30:00",
        },
    }

    await event_utils.process_event(event, bot, timezone_offset=0)

    assert len(bot.messages) == 1
    message = bot.messages[0]
    assert "Haircut" in message["text"]
    assert "Alex" in message["text"]
    assert "25.11.2026" in message["text"]
    assert any(
        button.callback_data == "rebook_service:3"
        for row in message["reply_markup"].inline_keyboard
        for button in row
    )
    assert calls == []


def test_inactive_services_are_labelled_and_not_offered_for_booking():
    screen = client_ui.services_list([
        {"id": 1, "name": "Active", "price": 10, "is_active": True},
        {"id": 2, "name": "Paused", "price": 20, "is_active": False},
    ])
    labels = [
        button.text
        for row in screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    ]
    assert any("(неактивно)" in label for label in labels)

    detail = client_ui.service_detail(
        {"id": 2, "name": "Paused", "is_active": False},
        [],
    )
    callbacks = [
        button.callback_data
        for row in detail.markup.inline_keyboard
        for button in row
        if button.callback_data
    ]
    assert not any(callback.startswith("choose_booking_staff:") for callback in callbacks)


@pytest.mark.asyncio
async def test_staff_activation_uses_endpoint_and_displays_reactivated_services(monkeypatch):
    callback = FakeCallback("staff_activate:5")
    requests = []
    screens = []

    async def fake_api_request(method, endpoint, **_kwargs):
        requests.append((method, endpoint))
        return {
            "staff": {"id": 5, "name": "Alex", "is_active": True},
            "reactivated_services": [{"id": 3, "name": "Haircut"}],
        }

    async def capture(_message, screen):
        screens.append(screen)

    monkeypatch.setattr(staff_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(staff_handlers, "show", capture)
    owner_token = current_owner_tg_id.set(42)
    try:
        await staff_handlers.admin_staff_activate(callback, _state())
    finally:
        current_owner_tg_id.reset(owner_token)

    assert requests == [("POST", "/admin/staffs/5/activate/")]
    assert "активирован" in screens[0].text
    assert "Восстановлено услуг: <b>1</b>" in screens[0].text


def test_staff_card_shows_manual_activation_for_temporary_leave():
    screen = admin_ui.admin_staff_detail(
        {
            "id": 5,
            "name": "Alex",
            "is_active": True,
            "inactive_from": "2026-11-21",
            "inactive_until": "2026-11-30",
        },
        [],
    )
    callbacks = [
        button.callback_data
        for row in screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    ]
    assert "staff_activate:5" in callbacks
    assert "staff_leave_start:5" not in callbacks
    assert "активируйте сотрудника вручную" in screen.text
