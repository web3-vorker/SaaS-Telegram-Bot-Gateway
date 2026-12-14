import pytest

from bot.utils import events


@pytest.mark.asyncio
async def test_rescheduled_appointment_event_notifies_business_owner(monkeypatch):
    class FakeBot:
        def __init__(self):
            self.messages = []

        async def send_message(self, **kwargs):
            self.messages.append(kwargs)

    bot = FakeBot()
    marked_events = []

    async def fake_api_request(method, endpoint, api_key=None):
        marked_events.append((method, endpoint, api_key))
        return {}

    monkeypatch.setattr(events, "api_request", fake_api_request)
    event = {
        "id": 91,
        "type": "rescheduled_appointment_by_client",
        "payload": {
            "owner_tg_id": 321,
            "client_name": "Иван",
            "client_phone": "+79990001122",
            "client_tg_username": "ivan_salon",
            "service_name": "Стрижка",
            "staff_name": "Анна",
            "previous_start_time": "2026-11-24T10:00:00",
            "previous_end_time": "2026-11-24T11:00:00",
            "start_time": "2026-11-25T12:00:00",
            "end_time": "2026-11-25T13:00:00",
        },
    }

    await events.process_event(event, bot, timezone_offset=0)

    assert len(bot.messages) == 1
    message = bot.messages[0]
    assert message["chat_id"] == 321
    assert "Было: 24.11.2026 10:00–11:00" in message["text"]
    assert "Стало: 25.11.2026 12:00–13:00" in message["text"]
    assert "Телефон: <code>+79990001122</code>" in message["text"]
    assert "@ivan_salon" in message["text"]
    assert marked_events == []


@pytest.mark.asyncio
async def test_mark_sent_posts_event_ids_as_one_batch(monkeypatch):
    calls = []

    async def fake_api_request(method, endpoint, data=None, api_key=None):
        calls.append((method, endpoint, data, api_key))
        return {"event_ids": [91, 92], "count": 2}

    monkeypatch.setattr(events, "api_request", fake_api_request)

    assert await events._mark_sent([91, 92], "business-key")
    assert calls == [
        (
            "POST",
            "/api/v1/events/mark-sent/",
            {"event_ids": [91, 92]},
            "business-key",
        )
    ]


@pytest.mark.asyncio
async def test_poll_events_marks_successful_events_together(monkeypatch):
    class StopPolling(Exception):
        pass

    class FakeBot:
        id = 100

    class FakeBotManager:
        def get_registered_tokens(self):
            return ["token"]

        def get_api_key(self, token):
            return "business-key"

        async def get_bot(self, token):
            return FakeBot()

        def get_timezone_offset(self, token):
            return 0

    calls = []

    async def fake_api_request(method, endpoint, data=None, params=None, api_key=None):
        calls.append((method, endpoint, data, params, api_key))
        if method == "GET":
            return [{"id": 91}, {"id": 92}]
        return {"event_ids": data["event_ids"], "count": len(data["event_ids"])}

    async def fake_process_event(event, bot, timezone_offset):
        return event["id"] == 91

    async def stop_polling(_):
        raise StopPolling

    monkeypatch.setattr(events, "api_request", fake_api_request)
    monkeypatch.setattr(events, "process_event", fake_process_event)
    monkeypatch.setattr(events.asyncio, "sleep", stop_polling)

    with pytest.raises(StopPolling):
        await events.poll_events(FakeBotManager())

    assert calls == [
        ("GET", "/api/v1/events/", None, {"limit": 1000}, "business-key"),
        (
            "POST",
            "/api/v1/events/mark-sent/",
            {"event_ids": [91]},
            None,
            "business-key",
        ),
    ]
