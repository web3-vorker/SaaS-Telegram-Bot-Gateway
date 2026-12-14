from datetime import date
from types import SimpleNamespace

import pytest
from aiogram.types import ReplyKeyboardMarkup, ReplyKeyboardRemove

from bot.handlers import client as client_handlers
from bot.ui import client as client_ui
from bot.ui.core import Screen, btn, flow_reply, keyboard, parse_appt
from bot.utils.api import APIRequestError
from bot.utils.phone import phone_from_message


class FakeState:
    def __init__(self, data):
        self.data = data
        self.cleared = False

    async def get_data(self):
        return self.data

    async def clear(self):
        self.cleared = True


class FakeFlowState:
    def __init__(self):
        self.data = {"ui_msg_id": 700, "ui_msg_is_photo": False}

    async def get_data(self):
        return self.data

    async def update_data(self, **kwargs):
        self.data.update(kwargs)


class FakeFlowBot:
    def __init__(self):
        self.answers = []
        self.edits = []
        self.deleted = []

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))

    async def edit_message_text(self, **kwargs):
        self.edits.append(kwargs)


class FakeFlowMessage:
    def __init__(self):
        self.bot = FakeFlowBot()
        self.chat = SimpleNamespace(id=42)
        self.message_id = 701

    async def delete(self):
        return True

    async def answer(self, text, reply_markup=None, **_kwargs):
        self.bot.answers.append((text, reply_markup))
        return SimpleNamespace(message_id=702)


def test_phone_prompt_offers_contact_sharing_and_manual_input():
    screen = client_ui.ask_phone(
        name="Иван",
        service="Стрижка",
        price=1200,
        duration=60,
        staff="Анна",
        day=date(2026, 11, 20),
        slot="10:00–11:00",
    )

    assert isinstance(screen.reply_keyboard, ReplyKeyboardMarkup)
    assert screen.reply_keyboard.keyboard[0][0].text == "Поделиться номером"
    assert screen.reply_keyboard.keyboard[0][0].request_contact is True
    assert "введите его вручную" in screen.text


def test_phone_from_message_only_accepts_contacts_owned_by_sender():
    own_contact = SimpleNamespace(
        text=None,
        contact=SimpleNamespace(phone_number="+79990001122", user_id=42),
        from_user=SimpleNamespace(id=42),
    )
    other_contact = SimpleNamespace(
        text=None,
        contact=SimpleNamespace(phone_number="+79990001122", user_id=99),
        from_user=SimpleNamespace(id=42),
    )
    manual = SimpleNamespace(text=" +79990001122 ", contact=None, from_user=SimpleNamespace(id=42))

    assert phone_from_message(own_contact) == "+79990001122"
    assert phone_from_message(other_contact) is None
    assert phone_from_message(manual) == "+79990001122"


@pytest.mark.asyncio
async def test_flow_hides_contact_keyboard_and_keeps_inline_actions():
    message = FakeFlowMessage()
    state = FakeFlowState()
    screen = Screen(
        "Запись создана",
        keyboard([btn("Мои записи", "my_appointments")]),
        reply_keyboard=ReplyKeyboardRemove(),
    )

    await flow_reply(message, state, screen)

    assert message.bot.answers[0][1].remove_keyboard is True
    assert message.bot.edits[0]["reply_markup"].inline_keyboard[0][0].callback_data == "my_appointments"
    assert screen.reply_keyboard is None


@pytest.mark.asyncio
async def test_booking_uses_shared_contact_and_removes_reply_keyboard(monkeypatch):
    state = FakeState({
        "client_name": "Иван",
        "service_id": 3,
        "staff_id": 7,
        "service_name": "Стрижка",
        "service_price": 1200,
        "duration_minutes": 60,
        "staff_name": "Анна",
        "start_time": "2099-12-01T10:00:00+00:00",
        "end_time": "2099-12-01T11:00:00+00:00",
    })
    message = SimpleNamespace(
        text=None,
        contact=SimpleNamespace(phone_number="+79990001122", user_id=42),
        from_user=SimpleNamespace(id=42),
        chat=SimpleNamespace(id=42),
    )
    api_calls = []
    screens = []

    async def no_widget_flow(_message, _state):
        return False

    async def fake_api_request(method, endpoint, data=None, params=None):
        api_calls.append((method, endpoint, data, params))
        if endpoint == "/api/v1/clients/get-or-create/":
            return {"client": {"id": 5}}
        return {
            "service": {"name": "Стрижка", "price": 1200},
            "staff": {"name": "Анна"},
        }

    async def capture_screen(_message, _state, screen):
        screens.append(screen)

    monkeypatch.setattr(client_handlers, "handle_widget_phone_entry", no_widget_flow)
    monkeypatch.setattr(client_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(client_handlers, "flow_reply", capture_screen)
    monkeypatch.setattr(client_handlers, "utc_to_local", lambda value: value)
    monkeypatch.setattr(client_handlers, "_today", lambda: date(2099, 12, 1))

    await client_handlers.process_phone_entry(message, state)

    assert api_calls[0][3]["phone"] == "+79990001122"
    assert api_calls[1][2]["client_id"] == 5
    assert isinstance(screens[0].reply_keyboard, ReplyKeyboardRemove)
    assert state.cleared is True


def test_appointments_list_uses_summary_and_detail_buttons():
    appointment = parse_appt(
        {
            "id": 31,
            "start_time": "2099-12-01T10:00:00",
            "end_time": "2099-12-01T11:00:00",
            "service_id": 8,
            "staff_id": 13,
            "service": {"name": "Стрижка", "price": 1200},
            "staff": {"name": "Анна"},
        },
        lambda value: value,
    )

    screen = client_ui.my_appointments([appointment], date(2099, 12, 1))
    callbacks = [
        button.callback_data
        for row in screen.markup.inline_keyboard
        for button in row
    ]

    assert appointment.service_id == 8
    assert appointment.staff_id == 13
    assert appointment.source_start_time == "2099-12-01T10:00:00"
    assert "Всего: 1 запись." in screen.text
    assert "Ближайшая запись" in screen.text
    assert callbacks[0] == "view_appointment_31"
    assert screen.markup.inline_keyboard[0][0].text == "Стрижка • Анна • 01.12.2099"

    detail = client_ui.appointment_detail(appointment, date(2099, 12, 1))
    detail_callbacks = [
        button.callback_data
        for row in detail.markup.inline_keyboard
        for button in row
    ]

    assert "Услуга: Стрижка" in detail.text
    assert "Мастер: Анна" in detail.text
    assert "reschedule_appointment_31" in detail_callbacks
    assert "cancel_appointment_31" in detail_callbacks


@pytest.mark.asyncio
@pytest.mark.parametrize(("appointment_client_id", "expected_title"), [
    (5, "Стрижка"),
    (99, "Запись не найдена"),
])
async def test_view_appointment_only_opens_current_clients_booking(
    monkeypatch,
    appointment_client_id,
    expected_title,
):
    callback = SimpleNamespace(
        data="view_appointment_31",
        from_user=SimpleNamespace(id=42, first_name="Иван", username=None),
        message=SimpleNamespace(),
        answer=lambda: None,
    )
    state = FakeState({})
    screens = []

    async def fake_answer():
        return None

    async def fake_get_profile(_user_id, _first_name, _tg_username):
        return {"client": {"id": 5}}

    async def fake_api_request(_method, endpoint):
        assert endpoint == "/api/v1/clients/5/appointments/"
        return [{
            "id": 31,
            "client_id": appointment_client_id,
            "start_time": "2099-12-01T10:00:00",
            "end_time": "2099-12-01T11:00:00",
            "service": {"name": "Стрижка", "price": 1200},
            "staff": {"name": "Анна"},
        }]

    async def capture_screen(_message, screen):
        screens.append(screen)

    callback.answer = fake_answer
    monkeypatch.setattr(client_handlers, "get_client_profile", fake_get_profile)
    monkeypatch.setattr(client_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(client_handlers, "show", capture_screen)
    monkeypatch.setattr(client_handlers, "utc_to_local", lambda value: value)
    monkeypatch.setattr(client_handlers, "_today", lambda: date(2099, 12, 1))

    await client_handlers.process_view_appointment(callback, state)

    assert state.cleared is True
    assert expected_title in screens[0].text
    if appointment_client_id == 99:
        assert "Стрижка" not in screens[0].text


@pytest.mark.asyncio
async def test_reschedule_selection_posts_same_appointment_and_clears_state_on_success(monkeypatch):
    class RescheduleState(FakeState):
        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, state):
            self.state = state

    state = RescheduleState({
        "available_slots": ["2099-12-01T10:00:00"],
        "duration_minutes": 60,
        "service_id": 8,
        "staff_id": 13,
        "date": "2099-12-01",
        "reschedule_appointment_id": 31,
        "expected_start_time": "2099-11-25T10:00:00",
        "service_name": "Стрижка",
        "service_price": 1200,
        "staff_name": "Анна",
    })
    api_calls = []
    screens = []

    async def fake_api_request(method, endpoint, data=None, params=None):
        api_calls.append((method, endpoint, data, params))
        return {"appointment_id": 31, "id": 31}

    async def capture_screen(_message, screen):
        screens.append(screen)

    callback = SimpleNamespace(
        data="time_slot_0",
        from_user=SimpleNamespace(id=42, first_name="Иван", username=None),
        message=SimpleNamespace(message_id=701),
        answer=lambda: _async_none(),
    )

    monkeypatch.setattr(client_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(client_handlers, "show", capture_screen)
    monkeypatch.setattr(client_handlers, "utc_to_local", lambda value: value)
    monkeypatch.setattr(client_handlers, "_today", lambda: date(2099, 12, 1))

    await client_handlers.process_timesheet_selection(callback, state)

    assert api_calls == [(
        "POST",
        "/api/v1/appointments/31/reschedule/",
        {
            "client_tg_id": 42,
            "expected_start_time": "2099-11-25T10:00:00",
            "start_time": "2099-12-01T10:00:00",
        },
        None,
    )]
    assert "перенесена" in screens[0].text
    assert state.cleared is True


@pytest.mark.asyncio
async def test_reschedule_conflict_refreshes_expected_start_and_available_slots(monkeypatch):
    class RescheduleState(FakeState):
        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, state):
            self.state = state

    state = RescheduleState({
        "available_slots": ["2099-12-01T10:00:00"],
        "duration_minutes": 60,
        "service_id": 8,
        "staff_id": 13,
        "date": "2099-12-01",
        "reschedule_appointment_id": 31,
        "expected_start_time": "2099-11-25T10:00:00",
        "service_name": "Стрижка",
        "service_price": 1200,
        "staff_name": "Анна",
    })
    api_calls = []
    screens = []

    async def fake_api_request(method, endpoint, data=None, params=None):
        api_calls.append((method, endpoint, data, params))
        if method == "POST":
            raise APIRequestError("CONFLICT", status=409)
        if endpoint == "/api/v1/clients/5/appointments/":
            return [{
                "id": 31,
                "client_tg_id": 42,
                "service_id": 8,
                "staff_id": 13,
                "start_time": "2099-11-26T10:00:00",
            }]
        return ["2099-12-01T10:30:00"]

    async def capture_screen(_message, screen):
        screens.append(screen)

    async def fake_profile(_tg_id, _first_name, _tg_username):
        return {"client": {"id": 5}}

    callback = SimpleNamespace(
        data="time_slot_0",
        from_user=SimpleNamespace(id=42, first_name="Иван", username=None),
        message=SimpleNamespace(message_id=701),
        answer=lambda: _async_none(),
    )

    monkeypatch.setattr(client_handlers, "api_request", fake_api_request)
    monkeypatch.setattr(client_handlers, "get_client_profile", fake_profile)
    monkeypatch.setattr(client_handlers, "show", capture_screen)
    monkeypatch.setattr(client_handlers, "utc_to_local", lambda value: value)
    monkeypatch.setattr(client_handlers, "_today", lambda: date(2099, 12, 1))

    await client_handlers.process_timesheet_selection(callback, state)

    assert state.data["expected_start_time"] == "2099-11-26T10:00:00"
    assert state.data["available_slots"] == ["2099-12-01T10:30:00"]
    assert state.state == client_handlers.BookingStates.choosing_time
    assert screens[0].text.find("Выберите время") >= 0
    assert len(api_calls) == 3


@pytest.mark.asyncio
async def test_rescheduling_with_no_days_does_not_offer_changing_master(monkeypatch):
    class RescheduleState(FakeState):
        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, state):
            self.state = state

    state = RescheduleState({"reschedule_appointment_id": 31})
    screens = []

    async def no_free_days(*_args, **_kwargs):
        return []

    async def capture_screen(_message, screen):
        screens.append(screen)

    callback = SimpleNamespace(message=SimpleNamespace())
    monkeypatch.setattr(client_handlers, "api_request", no_free_days)
    monkeypatch.setattr(client_handlers, "show", capture_screen)

    await client_handlers._start_booking_for_staff(
        callback,
        state,
        {"id": 8, "name": "Стрижка", "price": 1200, "duration_minutes": 60},
        {"id": 13, "name": "Анна"},
    )

    buttons = [
        button.callback_data
        for row in screens[0].markup.inline_keyboard
        for button in row
    ]
    assert state.cleared is True
    assert "my_appointments" in buttons
    assert "back_to_staff" not in buttons


async def _async_none():
    return None
