import asyncio
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bot.db.base import Base
from bot.db.models.analytics_report_delivery import AnalyticsReportDelivery
from bot.handlers import analytics as analytics_handler
from bot.services import analytics_reports
from bot.utils import api as api_client
from bot.utils.api import APIRequestError
from bot.utils.context import current_api_key


@pytest_asyncio.fixture
async def session_factory(tmp_path):
    database_path = (tmp_path / "analytics-test.db").as_posix()
    engine = create_async_engine(f"sqlite+aiosqlite:///{database_path}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


class FakeBot:
    id = 9087

    def __init__(self, fail_document=None):
        self.fail_document = fail_document
        self.documents = []
        self.messages = []

    async def send_document(self, chat_id, document):
        if self.fail_document:
            raise self.fail_document
        self.documents.append((chat_id, document))

    async def send_message(self, chat_id, text):
        self.messages.append((chat_id, text))


class FakeBotManager:
    def __init__(self, bot):
        self.bot = bot

    def get_token_by_tg_id(self, bot_tg_id):
        return "registered-token" if bot_tg_id == self.bot.id else None

    def get_api_key(self, token):
        assert token == "registered-token"
        return "business-secret"

    async def get_bot(self, token):
        assert token == "registered-token"
        return self.bot


async def make_delivery(session_factory, action_key="csv:9087:callback:action-1"):
    return await analytics_reports.create_or_get_delivery(
        session_factory,
        action_key=action_key,
        bot_tg_id=9087,
        recipient_chat_id=1234,
        api_key="business-secret",
    )


@pytest.mark.asyncio
async def test_analytics_menu_requires_existing_owner_check(monkeypatch):
    answers = []
    user = SimpleNamespace(id=12, first_name="Client")
    message = SimpleNamespace(
        from_user=user,
        answer=lambda text, **kwargs: _record_answer(answers, text, kwargs),
    )
    monkeypatch.setattr(
        analytics_handler, "get_client_profile", lambda *_: _async_result({"is_owner": False})
    )
    token = current_api_key.set("api-key")
    try:
        await analytics_handler.analytics_menu(message)
    finally:
        current_api_key.reset(token)
    assert len(answers) == 1
    assert "только владельцу" in answers[0][0]


def test_gateway_health_endpoint_is_available():
    from api.main import health

    assert asyncio.run(health()) == {"status": "ok"}


async def _async_result(value):
    return value


async def _record_answer(answers, text, kwargs):
    answers.append((text, kwargs))


@pytest.mark.asyncio
async def test_report_context_is_reused_per_action_and_fresh_per_new_action(session_factory):
    first, created = await make_delivery(session_factory)
    retry, retry_created = await make_delivery(session_factory)
    second, second_created = await make_delivery(
        session_factory, action_key="csv:9087:callback:action-2"
    )
    assert created and not retry_created and second_created
    assert first.idempotency_key == retry.idempotency_key
    assert first.correlation_id == retry.correlation_id
    assert first.idempotency_key != second.idempotency_key
    assert first.correlation_id != second.correlation_id


@pytest.mark.asyncio
async def test_api_client_preserves_gateway_base_and_merges_analytics_headers(monkeypatch):
    observed = {}

    class Response:
        status = 202
        url = "https://gateway.example/api/v1/analytics/reports"

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def json(self):
            return {"report_id": "report-1"}

        async def text(self):
            return ""

    class Session:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def post(self, url, **kwargs):
            observed["url"] = url
            observed.update(kwargs)
            return Response()

    monkeypatch.setattr(api_client.aiohttp, "ClientSession", Session)
    result = await api_client.api_request(
        "POST",
        "/api/v1/analytics/reports",
        data={"report_type": "appointments_csv"},
        api_key="business-secret",
        headers={
            "Idempotency-Key": "idempotency-uuid",
            "X-Correlation-ID": "correlation-uuid",
        },
        expected_statuses=(202,),
    )
    assert result["report_id"] == "report-1"
    assert observed["url"] == f"{api_client.API_URL}/api/v1/analytics/reports"
    assert observed["headers"] == {
        "X-API-Key": "business-secret",
        "Idempotency-Key": "idempotency-uuid",
        "X-Correlation-ID": "correlation-uuid",
    }


@pytest.mark.parametrize(
    ("action", "endpoint", "payload", "expected_label"),
    [
        (
            "appointments",
            "/api/v1/analytics/appointments/",
            {"period": "30 days", "status_counts": {}, "total": 1, "popular_times": []},
            "Записи",
        ),
        (
            "staff-load",
            "/api/v1/analytics/staff-load/",
            {"period": "30 days", "items": []},
            "Загрузка сотрудников",
        ),
        (
            "revenue",
            "/api/v1/analytics/revenue/",
            {
                "period": "30 days",
                "appointments": 1,
                "revenue": 25,
                "by_staff": [],
                "by_service": [],
            },
            "Выручка",
        ),
        (
            "services",
            "/api/v1/analytics/services/",
            {"period": "30 days", "items": []},
            "Популярность услуг",
        ),
        (
            "clients",
            "/api/v1/analytics/clients/",
            {
                "period": "30 days",
                "total": 4,
                "new": 1,
                "active": 2,
                "returning": 1,
                "repeat_rate_percent": 25,
                "items": [],
            },
            "Клиенты",
        ),
        (
            "new-clients",
            "/api/v1/analytics/clients/new/",
            {"period": "30 days", "new_clients": 1},
            "Новых клиентов",
        ),
    ],
)
@pytest.mark.asyncio
async def test_sync_analytics_callbacks_call_contract_endpoints_and_render(
    monkeypatch, action, endpoint, payload, expected_label
):
    answers = []
    calls = []

    async def owner_profile(*_):
        return {"is_owner": True}

    async def analytics_request(method, requested_endpoint, **kwargs):
        calls.append((method, requested_endpoint, kwargs))
        return payload

    async def answer_callback():
        return None

    class Message:
        async def answer(self, text, **kwargs):
            answers.append((text, kwargs))

    monkeypatch.setattr(analytics_handler, "get_client_profile", owner_profile)
    monkeypatch.setattr(analytics_handler, "api_request", analytics_request)
    callback = SimpleNamespace(
        data=f"analytics:{action}",
        from_user=SimpleNamespace(id=12, first_name="Owner"),
        message=Message(),
        answer=answer_callback,
    )
    token = current_api_key.set("business-secret")
    try:
        await analytics_handler.analytics_action(callback)
    finally:
        current_api_key.reset(token)

    assert calls[0][0:2] == ("GET", endpoint)
    assert calls[0][2]["api_key"] == "business-secret"
    assert calls[0][2]["headers"]["X-Correlation-ID"]
    assert expected_label in answers[0][0]


@pytest.mark.asyncio
async def test_csv_request_reuses_correlation_and_idempotency_headers(
    monkeypatch, session_factory
):
    bot = FakeBot()
    message = SimpleNamespace(
        from_user=SimpleNamespace(id=12, first_name="Owner"),
        bot=bot,
        message_id=45,
        chat=SimpleNamespace(id=1234),
        answer=lambda text, **kwargs: _record_answer([], text, kwargs),
    )
    calls = []

    async def owner_profile(*_):
        return {"is_owner": True}

    async def analytics_request(method, endpoint, **kwargs):
        calls.append((method, endpoint, kwargs.copy()))
        if len(calls) == 1:
            raise APIRequestError("TIMEOUT")
        return {"report_id": "report-1", "status": "PENDING"}

    monkeypatch.setattr(analytics_handler, "get_client_profile", owner_profile)
    monkeypatch.setattr(analytics_handler, "api_request", analytics_request)
    monkeypatch.setattr(analytics_handler, "SessionFactory", session_factory)
    token = current_api_key.set("business-secret")
    try:
        await analytics_handler.analytics_csv_command(message)
    finally:
        current_api_key.reset(token)

    assert len(calls) == 2
    assert calls[0][1] == "/api/v1/analytics/reports"
    assert calls[0][2]["headers"] == calls[1][2]["headers"]
    assert calls[0][2]["headers"]["Idempotency-Key"]
    assert calls[0][2]["headers"]["X-Correlation-ID"]
    assert calls[0][2]["api_key"] == "business-secret"
    assert calls[1][2]["expected_statuses"] == (202,)
    async with session_factory() as session:
        delivery = await session.scalar(select(AnalyticsReportDelivery))
    assert delivery.report_id == "report-1"
    assert delivery.status == "PENDING"


@pytest.mark.asyncio
async def test_early_duplicate_result_event_is_correlated_and_sent_once(
    monkeypatch, session_factory
):
    delivery, _ = await make_delivery(session_factory)
    bot = FakeBot()
    manager = FakeBotManager(bot)
    calls = []

    async def download_url(report_id, api_key, correlation_id):
        calls.append((report_id, api_key, correlation_id))
        return "https://object.example/report.csv?signature=secret"

    async def download(_url):
        return b"id,name\r\n1,Client\r\n"

    monkeypatch.setattr(analytics_reports, "get_report_download_url", download_url)
    monkeypatch.setattr(analytics_reports, "download_report", download)
    event = {
        "event_id": "evt-1",
        "report_id": "report-early",
        "business_id": "business-1",
        "correlation_id": delivery.correlation_id,
        "completed_at": "2026-12-12T00:00:00Z",
    }
    await analytics_reports.process_report_event(
        analytics_reports.COMPLETED_STREAM, event, manager, session_factory
    )
    await analytics_reports.process_report_event(
        analytics_reports.COMPLETED_STREAM, event, manager, session_factory
    )
    # The HTTP 202 response may arrive after the stream event.
    await analytics_reports.attach_report_response(
        session_factory, delivery.correlation_id, "report-early"
    )

    async with session_factory() as session:
        stored = await session.scalar(select(AnalyticsReportDelivery))
    assert stored.report_id == "report-early"
    assert stored.business_id == "business-1"
    assert stored.status == "SENT"
    assert len(bot.documents) == 1
    assert calls == [("report-early", "business-secret", delivery.correlation_id)]


@pytest.mark.asyncio
async def test_download_url_uses_business_key_and_file_download_is_direct(
    monkeypatch,
):
    api_calls = []

    async def fake_api_request(method, endpoint, **kwargs):
        api_calls.append((method, endpoint, kwargs))
        return {"url": "https://object.example/private.csv?signature=redacted", "expires_in": 900}

    class Response:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def read(self):
            return b"csv-data"

    class Session:
        def __init__(self, **kwargs):
            self.options = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        def get(self, url, **kwargs):
            observed_downloads.append((url, kwargs))
            return Response()

    observed_downloads = []
    monkeypatch.setattr(analytics_reports, "api_request", fake_api_request)
    monkeypatch.setattr(analytics_reports.aiohttp, "ClientSession", Session)
    url = await analytics_reports.get_report_download_url(
        "report-1", "business-secret", "correlation-1"
    )
    contents = await analytics_reports.download_report(url)
    assert api_calls[0][1] == "/api/v1/analytics/reports/report-1/download-url"
    assert api_calls[0][2]["api_key"] == "business-secret"
    assert api_calls[0][2]["headers"] == {"X-Correlation-ID": "correlation-1"}
    assert contents == b"csv-data"
    assert observed_downloads == [
        ("https://object.example/private.csv?signature=redacted", {"allow_redirects": False})
    ]


@pytest.mark.asyncio
async def test_failed_report_notifies_recipient_and_deduplicates(session_factory):
    delivery, _ = await make_delivery(session_factory)
    bot = FakeBot()
    manager = FakeBotManager(bot)
    fields = {
        "event_id": "evt-failed",
        "report_id": "report-failed",
        "business_id": "business-1",
        "correlation_id": delivery.correlation_id,
        "error_code": "REPORT_GENERATION_FAILED",
    }
    await analytics_reports.process_report_event(
        analytics_reports.FAILED_STREAM, fields, manager, session_factory
    )
    await analytics_reports.process_report_event(
        analytics_reports.FAILED_STREAM, fields, manager, session_factory
    )
    async with session_factory() as session:
        stored = await session.scalar(select(AnalyticsReportDelivery))
    assert stored.status == "FAILED"
    assert stored.error_code == "REPORT_GENERATION_FAILED"
    assert stored.failure_notified is True
    assert len(bot.messages) == 1
    assert bot.messages[0][0] == 1234


@pytest.mark.asyncio
async def test_concurrent_failure_notices_are_claimed_once(session_factory):
    delivery, _ = await make_delivery(session_factory)
    entered_send = asyncio.Event()
    release_send = asyncio.Event()

    class SlowBot(FakeBot):
        async def send_message(self, chat_id, text):
            self.messages.append((chat_id, text))
            entered_send.set()
            await release_send.wait()

    first_bot = SlowBot()
    second_bot = FakeBot()
    first = asyncio.create_task(
        analytics_reports._notify_failure(
            session_factory, delivery.id, first_bot, 1234, "REPORT_GENERATION_FAILED"
        )
    )
    await entered_send.wait()
    await analytics_reports._notify_failure(
        session_factory, delivery.id, second_bot, 1234, "REPORT_GENERATION_FAILED"
    )
    release_send.set()
    await first

    assert len(first_bot.messages) == 1
    assert second_bot.messages == []
    async with session_factory() as session:
        stored = await session.get(AnalyticsReportDelivery, delivery.id)
    assert stored.failure_notified is True


@pytest.mark.asyncio
async def test_failed_failure_notice_releases_claim_for_retry(session_factory):
    delivery, _ = await make_delivery(session_factory)

    class FailingBot(FakeBot):
        async def send_message(self, chat_id, text):
            raise RuntimeError("Telegram unavailable")

    with pytest.raises(RuntimeError, match="Telegram unavailable"):
        await analytics_reports._notify_failure(
            session_factory,
            delivery.id,
            FailingBot(),
            1234,
            "REPORT_GENERATION_FAILED",
        )

    async with session_factory() as session:
        stored = await session.get(AnalyticsReportDelivery, delivery.id)
    assert stored.failure_notified is False


@pytest.mark.asyncio
async def test_atomic_claim_allows_only_one_sender(session_factory):
    delivery, _ = await make_delivery(session_factory)
    await analytics_reports.attach_report_response(
        session_factory, delivery.correlation_id, "report-claim"
    )
    async with session_factory() as session:
        stored = await session.scalar(select(AnalyticsReportDelivery))
        stored.report_status = "COMPLETED"
        await session.commit()
    claims = await asyncio.gather(
        analytics_reports._claim_delivery(session_factory, "report-claim"),
        analytics_reports._claim_delivery(session_factory, "report-claim"),
    )
    assert sum(claim[0] == "CLAIMED" for claim in claims) == 1
    assert sum(claim[0] == "SENDING" for claim in claims) == 1


@pytest.mark.asyncio
async def test_telegram_timeout_transitions_to_unknown_without_resend(
    monkeypatch, session_factory
):
    delivery, _ = await make_delivery(session_factory)
    await analytics_reports.attach_report_response(
        session_factory, delivery.correlation_id, "report-timeout"
    )
    async with session_factory() as session:
        stored = await session.scalar(select(AnalyticsReportDelivery))
        stored.report_status = "COMPLETED"
        await session.commit()
    bot = FakeBot(fail_document=asyncio.TimeoutError())
    manager = FakeBotManager(bot)
    monkeypatch.setattr(
        analytics_reports,
        "get_report_download_url",
        lambda *_: _async_result("https://object.example/report.csv"),
    )
    monkeypatch.setattr(
        analytics_reports, "download_report", lambda *_: _async_result(b"csv")
    )
    await analytics_reports.deliver_completed_report(
        session_factory, "report-timeout", manager
    )
    await analytics_reports.deliver_completed_report(
        session_factory, "report-timeout", manager
    )
    async with session_factory() as session:
        stored = await session.scalar(select(AnalyticsReportDelivery))
    assert stored.status == "UNKNOWN"
    assert len(bot.messages) == 1


@pytest.mark.asyncio
async def test_unclassified_telegram_send_error_is_unknown_without_resend(
    monkeypatch, session_factory
):
    delivery, _ = await make_delivery(session_factory)
    await analytics_reports.attach_report_response(
        session_factory, delivery.correlation_id, "report-unknown"
    )
    async with session_factory() as session:
        stored = await session.scalar(select(AnalyticsReportDelivery))
        stored.report_status = "COMPLETED"
        await session.commit()
    bot = FakeBot(fail_document=RuntimeError("ambiguous Telegram result"))
    manager = FakeBotManager(bot)
    monkeypatch.setattr(
        analytics_reports,
        "get_report_download_url",
        lambda *_: _async_result("https://object.example/report.csv"),
    )
    monkeypatch.setattr(
        analytics_reports, "download_report", lambda *_: _async_result(b"csv")
    )

    await analytics_reports.deliver_completed_report(
        session_factory, "report-unknown", manager
    )
    await analytics_reports.deliver_completed_report(
        session_factory, "report-unknown", manager
    )

    async with session_factory() as session:
        stored = await session.scalar(select(AnalyticsReportDelivery))
    assert stored.status == "UNKNOWN"
    assert stored.error_code == "TELEGRAM_DELIVERY_UNKNOWN"
    assert len(bot.messages) == 1


@pytest.mark.asyncio
async def test_stream_consumer_reclaims_and_acks_only_after_processing(monkeypatch):
    persisted = []
    ack_order = []

    class FakeRedis:
        async def xgroup_create(self, *args, **kwargs):
            return None

        async def xautoclaim(self, *args, **kwargs):
            if args[0] == analytics_reports.COMPLETED_STREAM:
                return "0-0", [("5-0", {"report_id": "r1"})], []
            return "0-0", [], []

        async def xreadgroup(self, *args, **kwargs):
            raise asyncio.CancelledError

        async def xack(self, stream, group, message_id):
            ack_order.append((stream, group, message_id, list(persisted)))

        async def aclose(self):
            return None

    fake_redis = FakeRedis()
    monkeypatch.setattr(
        analytics_reports.Redis, "from_url", lambda *_args, **_kwargs: fake_redis
    )

    async def persist_first(*_args):
        persisted.append("committed")
        return True

    monkeypatch.setattr(analytics_reports, "process_report_event", persist_first)
    with pytest.raises(asyncio.CancelledError):
        await analytics_reports.consume_analytics_report_events(
            FakeBotManager(FakeBot()), "redis://internal", session_factory=None
        )
    assert ack_order == [
        (analytics_reports.COMPLETED_STREAM, analytics_reports.CONSUMER_GROUP, "5-0", ["committed"])
    ]
