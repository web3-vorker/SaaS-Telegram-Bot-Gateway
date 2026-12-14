import json
import zlib
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from bot.handlers import admin_widgets, widgets
from bot.states import BookingStates
from bot.utils import events as event_utils
from bot.utils.phone import phone_from_message
from bot.widgets.api import (
    ALLOWED_UPDATES,
    MAX_WIDGET_STATE_BYTES,
    AnswerWidgetQuery,
    EditMessageWidgetData,
    SendWidget,
    encode_widget_state,
    validate_widget_html,
)


class FakeBot:
    id = 987654

    def __init__(self):
        self.api_methods = []
        self.widget_states = []
        self.messages = []

    async def __call__(self, method):
        self.api_methods.append(method)
        if isinstance(method, SendWidget):
            return SimpleNamespace(message_id=700)
        if isinstance(method, EditMessageWidgetData):
            self.widget_states.append(json.loads(method.chat_data))
        return True

    async def send_message(self, *, chat_id, text):
        self.messages.append((chat_id, text))
        return SimpleNamespace(message_id=901)

    async def edit_message_text(self, **kwargs):
        self.messages.append(kwargs)

    async def delete_message(self, chat_id, message_id):
        return True


class FakeMessage:
    def __init__(self, bot, text, user_id=42, contact=None):
        self.bot = bot
        self.text = text
        self.contact = contact
        self.from_user = SimpleNamespace(id=user_id)
        self.chat = SimpleNamespace(id=user_id)
        self.responses = []
        self.reply_markups = []

    async def answer(self, text, reply_markup=None):
        self.responses.append(text)
        self.reply_markups.append(reply_markup)
        return SimpleNamespace(message_id=902)


def _widget_state_context(storage=None, *, user_id=42, bot_id=FakeBot.id):
    return FSMContext(
        storage=storage or MemoryStorage(),
        key=StorageKey(bot_id=bot_id, chat_id=user_id, user_id=user_id),
    )


def _query(action, *, message_id=700, user_id=42):
    return {
        "id": f"query-{action}",
        "from": {"id": user_id},
        "chat": {"id": user_id, "type": "private"},
        "message_id": message_id,
        "type": {"type": "data"},
        "data": action,
    }


def test_widget_api_method_names_and_allowed_updates():
    assert SendWidget(chat_id=42, html="<p>x</p>", caption="Запись", chat_data="{}").__api_method__ == "sendWidget"
    assert AnswerWidgetQuery(widget_query_id="query-1").__api_method__ == "answerWidgetQuery"
    assert EditMessageWidgetData(chat_id=42, message_id=5, chat_data="{}").__api_method__ == (
        "editMessageWidgetData"
    )
    assert "widget_query" in ALLOWED_UPDATES


def test_widget_html_and_state_respect_telegram_limits():
    html = (Path(__file__).parents[1] / "bot" / "widgets" / "booking.html").read_text(
        encoding="utf-8"
    )

    validate_widget_html(html)
    assert len(html.encode("utf-8")) <= 32_768
    assert len(zlib.compress(html.encode("utf-8"), level=9)) <= 4_096
    with pytest.raises(ValueError, match="1024 bytes"):
        encode_widget_state({"description": "я" * 600})
    with pytest.raises(ValueError, match="32768 bytes"):
        validate_widget_html("x" * 32_769)


def test_service_card_paginates_all_staff_with_embedded_photo():
    flow = {
        "view": "service",
        "service": {"id": 3, "name": "Стрижка"},
        "service_image": "data:image/jpeg;base64,abc",
        "staffs": [{"id": staff_id, "name": f"Мастер {staff_id}"} for staff_id in range(6)],
    }

    first_page = json.loads(widgets._widget_state(flow))
    assert [item["id"] for item in first_page["items"]] == [0, 1]
    assert first_page["pages"] == 3

    assert widgets._page_for(flow, "p1") is True
    second_page = json.loads(widgets._widget_state(flow))
    assert [item["id"] for item in second_page["items"]] == [2, 3]
    assert second_page["page"] == 1


@pytest.mark.asyncio
async def test_start_admin_day_widget_sends_and_tracks_widget(monkeypatch):
    bot = FakeBot()
    message = SimpleNamespace(
        bot=bot,
        chat=SimpleNamespace(id=42, type="private"),
        from_user=SimpleNamespace(id=42),
        answers=[],
    )
    state = _widget_state_context()

    async def fake_api_request(method, endpoint, *, params=None):
        assert method == "GET"
        assert endpoint == "/admin/appointments/day/"
        assert params == {"date": "2026-05-01"}
        return {
            "date": "2026-05-01",
            "working_windows": [
                {"start": "2026-05-01T09:00:00+03:00", "end": "2026-05-01T18:00:00+03:00"}
            ],
            "staff": [
                {
                    "name": "Анна",
                    "appointments": [
                        {
                            "start_time": "2026-05-01T10:00:00+03:00",
                            "end_time": "2026-05-01T11:00:00+03:00",
                            "status": "scheduled",
                            "client_name": "Иван",
                            "service_name": "Стрижка",
                        }
                    ],
                }
            ],
        }

    monkeypatch.setattr(admin_widgets, "api_request", fake_api_request)

    await admin_widgets.start_admin_day_widget(message, state, date(2026, 5, 1))

    sent = bot.api_methods[-1]
    saved = await state.get_data()
    assert isinstance(sent, SendWidget)
    assert sent.allow_queries is True
    assert json.loads(sent.chat_data)["staff"][0]["appointments"][0]["client"] == "Иван"
    assert saved["admin_day_widget"] is True
    assert saved["admin_day_message_id"] == 700


@pytest.mark.asyncio
async def test_start_booking_widget_sends_widget_and_stores_authoritative_session(monkeypatch):
    bot = FakeBot()
    message = SimpleNamespace(
        bot=bot,
        chat=SimpleNamespace(id=42, type="private"),
        answers=[],
        answer=lambda *args, **kwargs: None,
    )
    message.answer = _answer_message(message)
    state = _widget_state_context()

    async def fake_api_request(method, endpoint, data=None, params=None):
        assert (method, endpoint) == ("GET", "/api/v1/services/")
        return [
            {
                "id": 3,
                "name": "Стрижка",
                "price": 1200,
                "duration_minutes": 60,
            }
        ]

    monkeypatch.setattr(widgets, "api_request", fake_api_request)

    await widgets.start_booking_widget(message, state, user_id=42)

    sent = bot.api_methods[-1]
    assert isinstance(sent, SendWidget)
    assert sent.allow_queries is True
    assert sent.chat_id == 42
    assert json.loads(sent.chat_data)["items"][0]["id"] == 3
    saved = await state.get_data()
    assert saved["widget_message_id"] == 700
    assert saved["widget_user_id"] == 42
    assert await state.get_state() == BookingStates.choosing_service.state


def _answer_message(message):
    async def answer(text, **_kwargs):
        message.answers.append(text)

    return answer


@pytest.mark.asyncio
async def test_widget_booking_flow_selects_service_staff_slot_and_confirms(monkeypatch):
    bot = FakeBot()
    state = _widget_state_context()
    flow = {
        "view": "services",
        "page": 0,
        "services": [
            {
                "id": 3,
                "name": "Стрижка",
                "price": 1200,
                "duration_minutes": 60,
            }
        ],
        "chat_id": 42,
        "message_id": 700,
    }
    await state.update_data(
        widget_booking=True,
        widget_user_id=42,
        widget_chat_id=42,
        widget_message_id=700,
        widget_flow=flow,
    )
    monkeypatch.setattr(widgets, "_get_fsm", lambda *_args: state)
    apis = []

    async def fake_api_request(method, endpoint, data=None, params=None):
        apis.append((method, endpoint, data, params))
        if endpoint == "/api/v1/services/":
            return [
                {
                    "id": 3,
                    "name": "Стрижка",
                    "price": 1200,
                    "duration_minutes": 60,
                    "description": "Классическая стрижка",
                }
            ]
        if endpoint == "/api/v1/services/3/staffs/":
            return [{"id": 7, "name": "Анна", "role": "Мастер", "bio": "Опыт"}]
        if endpoint == "/api/v1/staffs/7/free-days/":
            return [{"date": "2099-12-01", "slots_count": 1}]
        if endpoint == "/api/v1/staffs/7/free-slots/":
            return ["2099-12-01T10:00:00"]
        if endpoint == "/api/v1/clients/get-or-create/":
            return {"client": {"id": 5}}
        if endpoint == "/api/v1/appointments/create/":
            return {
                "id": 11,
                "start_time": "2099-12-01T10:00:00",
                "end_time": "2099-12-01T11:00:00",
                "service": {"name": "Стрижка", "price": 1200},
                "staff": {"name": "Анна"},
            }
        raise AssertionError(f"Unexpected API endpoint: {endpoint}")

    monkeypatch.setattr(widgets, "api_request", fake_api_request)

    for action in ("s3", "m7", "c", "d2099-12-01", "t0"):
        await widgets.handle_widget_query(bot, _query(action))

    saved = await state.get_data()
    assert await state.get_state() == BookingStates.entering_name.state
    assert saved["widget_flow"]["view"] == "contact"
    assert bot.messages[-1] == (42, "Введите имя, на которое оформить запись.")

    name_message = FakeMessage(bot, "Иван")
    assert await widgets.handle_widget_name_entry(name_message, state) is True
    assert await state.get_state() == BookingStates.entering_phone.state
    phone_keyboard = name_message.reply_markups[-1]
    assert phone_keyboard.keyboard[0][0].text == "Поделиться номером"
    assert phone_keyboard.keyboard[0][0].request_contact is True

    phone_message = FakeMessage(
        bot,
        None,
        contact=SimpleNamespace(phone_number="+79990001122", user_id=42),
    )
    assert await widgets.handle_widget_phone_entry(phone_message, state) is True
    assert bot.widget_states[-1]["view"] == "done"
    assert bot.widget_states[-1]["service_name"] == "Стрижка"
    assert await state.get_state() is None

    created = next(call for call in apis if call[1] == "/api/v1/appointments/create/")
    assert created[2]["client_id"] == 5
    assert created[2]["staff_id"] == 7
    assert created[2]["service_id"] == 3
    assert created[2]["start_time"] == "2099-12-01T10:00:00"


@pytest.mark.asyncio
async def test_widget_rejects_contact_belonging_to_another_user():
    bot = FakeBot()
    state = _widget_state_context()
    flow = {
        "view": "contact",
        "chat_id": 42,
        "message_id": 700,
        "service": {"id": 3, "name": "Стрижка"},
        "staff": {"id": 7, "name": "Анна"},
        "selected_slot": {"start": "2099-12-01T10:00:00", "end": "2099-12-01T11:00:00"},
    }
    await state.update_data(widget_booking=True, widget_flow=flow)
    await state.set_state(BookingStates.entering_phone)

    message = FakeMessage(
        bot,
        None,
        contact=SimpleNamespace(phone_number="+79990001122", user_id=99),
    )
    assert await widgets.handle_widget_phone_entry(message, state) is True
    assert await state.get_state() == BookingStates.entering_phone.state
    assert phone_from_message(message) is None
    assert message.reply_markups[-1].keyboard[0][0].request_contact is True


@pytest.mark.asyncio
async def test_stale_widget_query_is_answered_without_changing_any_state(monkeypatch):
    bot = FakeBot()
    state = _widget_state_context()
    monkeypatch.setattr(widgets, "_get_fsm", lambda *_args: state)

    await widgets.handle_widget_query(bot, _query("s3"))

    assert len(bot.api_methods) == 1
    answer = bot.api_methods[0]
    assert isinstance(answer, AnswerWidgetQuery)
    assert "устарела" in answer.data
    assert bot.widget_states == []


@pytest.mark.asyncio
async def test_failed_appointment_keeps_widget_session_active_for_back_navigation(monkeypatch):
    bot = FakeBot()
    state = _widget_state_context()
    flow = {
        "view": "contact",
        "chat_id": 42,
        "message_id": 700,
        "service": {"id": 3, "name": "Стрижка"},
        "staff": {"id": 7, "name": "Анна"},
        "selected_slot": {
            "start": "2099-12-01T10:00:00",
            "end": "2099-12-01T11:00:00",
            "label": "10:00",
        },
        "services": [{"id": 3, "name": "Стрижка"}],
    }
    await state.update_data(
        widget_booking=True,
        widget_user_id=42,
        widget_chat_id=42,
        widget_message_id=700,
        widget_flow=flow,
    )
    await state.set_state(BookingStates.entering_phone)
    monkeypatch.setattr(widgets, "_get_fsm", lambda *_args: state)

    async def fake_api_request(method, endpoint, data=None, params=None):
        if endpoint == "/api/v1/clients/get-or-create/":
            return {"client": {"id": 5}}
        if endpoint == "/api/v1/appointments/create/":
            raise widgets.APIRequestError("CONFLICT", status=409)
        raise AssertionError(f"Unexpected API endpoint: {endpoint}")

    monkeypatch.setattr(widgets, "api_request", fake_api_request)

    message = FakeMessage(bot, "+79990001122")
    assert await widgets.handle_widget_phone_entry(message, state) is True
    assert await state.get_state() == BookingStates.choosing_service.state
    assert (await state.get_data())["widget_booking"] is True
    assert bot.widget_states[-1]["view"] == "error"

    await widgets.handle_widget_query(bot, _query("v"))
    assert bot.widget_states[-1]["view"] == "services"
    assert await state.get_state() == BookingStates.choosing_service.state


def test_admin_day_pages_fit_widget_limit_and_keep_overlap_indicators():
    appointments = []
    start = datetime.fromisoformat("2026-05-01T09:00:00+03:00")
    for index in range(100):
        appointment_start = start + timedelta(minutes=5 * index)
        appointment_end = appointment_start + timedelta(minutes=30)
        appointments.append(
            {
                "start_time": appointment_start.isoformat(),
                "end_time": appointment_end.isoformat(),
                "client_name": f"Клиент {index}",
                "service_name": "Услуга",
                "status": "scheduled",
                "overlaps_with": [index + 1] if index < 99 else [],
                "client_overlaps_with": [],
            }
        )

    pages = admin_widgets._build_pages(
        {
            "date": "2026-05-01",
            "working_windows": [
                {
                    "start": "2026-05-01T09:00:00+03:00",
                    "end": "2026-05-01T18:00:00+03:00",
                }
            ],
            "staff": [{"name": "Анна", "appointments": appointments}],
        }
    )

    serialized_pages = [
        json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        for page in pages
    ]
    assert len(pages) > 1
    assert all(len(page) <= MAX_WIDGET_STATE_BYTES for page in serialized_pages)
    assert any(
        appointment["overlap"]
        for page in pages
        for staff in page["staff"]
        for appointment in staff["appointments"]
    )


@pytest.mark.asyncio
async def test_review_request_is_deduplicated_and_marked_sent(monkeypatch):
    storage = MemoryStorage()
    state = FSMContext(
        storage=storage,
        key=StorageKey(bot_id=FakeBot.id, chat_id=42, user_id=42),
    )
    monkeypatch.setattr(event_utils, "_client_state", lambda *_args: state)
    calls = []

    async def fake_api_request(method, endpoint, data=None, api_key=None):
        calls.append((method, endpoint, data, api_key))
        return {"event_id": 88}

    monkeypatch.setattr(event_utils, "api_request", fake_api_request)

    class ReviewBot(FakeBot):
        async def send_message(self, **kwargs):
            self.messages.append(kwargs)
            return SimpleNamespace(message_id=901)

    bot = ReviewBot()
    event = {
        "id": 88,
        "type": "review_request",
        "appointment_id": 19,
        "payload": {
            "client_tg_id": 42,
            "review_endpoint": "/api/v1/reviews/",
            "text": "Оцените визит",
        },
    }

    await event_utils.process_event(event, bot)
    await event_utils.process_event(event, bot)

    saved = await state.get_data()
    assert len(bot.messages) == 1
    assert saved["pending_reviews"]["901"]["appointment_id"] == 19
    assert calls == []


@pytest.mark.asyncio
async def test_review_reply_is_submitted_and_removed_from_pending_state(monkeypatch):
    from bot.handlers import client as client_handlers

    bot = FakeBot()
    state = FSMContext(
        storage=client_handlers.dp.storage,
        key=StorageKey(bot_id=bot.id, chat_id=42, user_id=42),
    )
    await state.update_data(
        pending_reviews={
            "901": {
                "appointment_id": 19,
                "client_tg_id": 42,
                "review_endpoint": "/api/v1/reviews/",
            }
        }
    )
    requests = []

    async def fake_api_request(method, endpoint, payload):
        requests.append((method, endpoint, payload))
        return {"id": 5}

    monkeypatch.setattr(client_handlers, "api_request", fake_api_request)
    answers = []

    async def answer(text):
        answers.append(text)

    message = SimpleNamespace(
        bot=bot,
        chat=SimpleNamespace(id=42),
        from_user=SimpleNamespace(id=42),
        reply_to_message=SimpleNamespace(message_id=901),
        text="Все понравилось",
        answer=answer,
    )

    await client_handlers.process_review_reply(message)

    assert requests == [
        (
            "POST",
            "/api/v1/reviews/",
            {"appointment_id": 19, "client_tg_id": 42, "text": "Все понравилось"},
        )
    ]
    assert (await state.get_data())["pending_reviews"] == {}
    assert answers == ["Спасибо за отзыв!"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "expected_action"),
    [("confirm", "confirm"), ("decline", "decline")],
)
async def test_appointment_confirmation_callback_calls_backend(monkeypatch, action, expected_action):
    from bot.handlers import client as client_handlers

    requests = []

    async def fake_api_request(method, endpoint, payload):
        requests.append((method, endpoint, payload))
        return {"appointment_id": 19, "status": "scheduled"}

    monkeypatch.setattr(client_handlers, "api_request", fake_api_request)
    answers = []
    edits = []

    async def answer(text=None, **kwargs):
        answers.append((text, kwargs))

    async def edit_text(text, **kwargs):
        edits.append((text, kwargs))

    callback = SimpleNamespace(
        data=f"appointment_{action}:19",
        from_user=SimpleNamespace(id=42),
        message=SimpleNamespace(edit_text=edit_text),
        answer=answer,
    )

    await client_handlers.process_appointment_confirmation(callback)

    assert requests == [
        (
            "POST",
            "/api/v1/appointments/19/confirmation/",
            {"client_tg_id": 42, "action": expected_action},
        )
    ]
    assert edits
    assert answers[-1][0] == "Ответ сохранён"
