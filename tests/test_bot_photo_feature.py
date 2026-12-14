import json
from types import SimpleNamespace

import aiohttp
import pytest
from aiogram.exceptions import TelegramBadRequest

from bot.handlers import admin as admin_handlers
from bot.handlers import client as client_handlers
from bot.handlers import services as service_handlers
from bot.handlers import staff as staff_handlers
from bot.handlers import widgets as widget_handlers
from bot.ui import admin as admin_ui
from bot.ui import client as client_ui
from bot.ui.core import Screen, show
from bot.utils import api as api_utils
from bot.utils.context import current_api_key
from bot.utils.media import MAX_PHOTO_SIZE, download_telegram_photo
from bot.widgets.api import EditMessageWidgetData, SendWidget


class FakeResponse:
    status = 200
    content_length = len(b"photo-bytes")
    headers = {"Content-Type": "image/jpeg"}

    class Content:
        async def iter_chunked(self, _size):
            yield b"photo-bytes"

    content = Content()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def json(self):
        return {"photo_url": "/uploads/photo.jpg"}

    async def read(self):
        return b"photo-bytes"


class FakeSession:
    def __init__(self, **_kwargs):
        self.response = FakeResponse()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    def post(self, url, *, headers, data):
        self.request = {"url": url, "headers": headers, "data": data}
        return self.response

    def patch(self, url, *, headers, json, params):
        self.request = {
            "method": "PATCH",
            "url": url,
            "headers": headers,
            "json": json,
            "params": params,
        }
        return self.response

    def get(self, url, **kwargs):
        self.request = {"url": url, **kwargs}
        return self.response

    def put(self, url, *, headers, data, allow_redirects=True):
        self.request = {
            "method": "PUT",
            "url": url,
            "headers": headers,
            "data": data,
            "allow_redirects": allow_redirects,
        }
        return self.response


@pytest.fixture(autouse=True)
def isolate_api_http_client(monkeypatch):
    monkeypatch.setattr(api_utils, "_http_client", None)


@pytest.mark.asyncio
async def test_api_request_reuses_global_http_client_and_closes_it(monkeypatch):
    class TrackingSession(FakeSession):
        def __init__(self):
            super().__init__()
            self.requests = []
            self.closed = False

        def get(self, url, **kwargs):
            self.requests.append(url)
            return super().get(url, **kwargs)

        async def close(self):
            self.closed = True

    sessions = []

    def create_session(**_kwargs):
        session = TrackingSession()
        sessions.append(session)
        return session

    monkeypatch.setattr(api_utils, "API_URL", "https://api.example.test")
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", create_session)

    await api_utils.api_request("GET", "/first/")
    await api_utils.api_request("GET", "/second/")

    assert len(sessions) == 1
    assert sessions[0].requests == [
        "https://api.example.test/first/",
        "https://api.example.test/second/",
    ]

    await api_utils.close_http_client()

    assert sessions[0].closed
    assert api_utils._http_client is None


@pytest.mark.asyncio
async def test_api_request_sends_authenticated_patch_with_json(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(api_utils, "API_URL", "https://api.example.test")
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)
    token = current_api_key.set("business-key")
    payload = {
        "name": "Новый салон",
        "bio": "Новое описание",
        "weekend_days": [5, 6],
    }
    try:
        result = await api_utils.api_request("PATCH", "/admin/business/", payload)
    finally:
        current_api_key.reset(token)

    assert result == {"photo_url": "/uploads/photo.jpg"}
    assert session.request == {
        "method": "PATCH",
        "url": "https://api.example.test/admin/business/",
        "headers": {"X-API-Key": "business-key"},
        "json": payload,
        "params": None,
    }


@pytest.mark.asyncio
async def test_api_upload_file_sends_authenticated_multipart(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(api_utils, "API_URL", "https://api.example.test")
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)
    token = current_api_key.set("business-key")
    try:
        result = await api_utils.api_upload_file(
            "/admin/services/3/photo",
            b"image-bytes",
            "photo.jpg",
            "image/jpeg",
        )
    finally:
        current_api_key.reset(token)

    assert result == {"photo_url": "/uploads/photo.jpg"}
    assert session.request["url"] == "https://api.example.test/admin/services/3/photo"
    assert session.request["headers"] == {"X-API-Key": "business-key"}
    form = session.request["data"]
    assert isinstance(form, aiohttp.FormData)
    options, headers, content = form._fields[0]
    assert options["name"] == "file"
    assert options["filename"] == "photo.jpg"
    assert headers["Content-Type"] == "image/jpeg"
    assert content == b"image-bytes"


def test_absolute_media_url_resolves_relative_urls(monkeypatch):
    monkeypatch.setattr(api_utils, "API_URL", "https://api.example.test/v1")

    assert api_utils.absolute_media_url("/uploads/staffs/1/a.jpg") == (
        "https://api.example.test/uploads/staffs/1/a.jpg"
    )
    assert api_utils.absolute_media_url("https://cdn.example.test/a.jpg") == (
        "https://cdn.example.test/a.jpg"
    )


@pytest.mark.asyncio
async def test_api_download_media_fetches_photo_from_backend(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(api_utils, "API_URL", "http://localhost:8000")
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)

    content, filename = await api_utils.api_download_media("/uploads/services/271/service.jpg")

    assert content == b"photo-bytes"
    assert filename == "service.jpg"
    assert session.request["url"] == "http://localhost:8000/uploads/services/271/service.jpg"


@pytest.mark.asyncio
async def test_photo_upload_uses_intent_put_without_key_then_confirms(monkeypatch):
    session = FakeSession()
    calls = []
    signed_url = "https://storage.example.test/object?signature=secret"
    intent = {
        "media_id": "media-123",
        "upload_url": signed_url,
        "method": "PUT",
        "headers": {"Content-Type": "image/jpeg", "x-amz-meta-kind": "photo"},
        "expires_in": 300,
    }
    key_contexts = []

    async def api_request(method, endpoint, data=None, params=None):
        key_contexts.append(current_api_key.get())
        calls.append((method, endpoint, data, params))
        return intent if endpoint.endswith("/upload-url/") else {"photo_url": "media-123"}

    monkeypatch.setattr(api_utils, "api_request", api_request)
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)

    token = current_api_key.set("business-key")
    try:
        result = await api_utils.api_upload_media(
            "/admin/staffs/7/photo",
            b"image-bytes",
            "photo.jpg",
            "image/jpeg",
        )
    finally:
        current_api_key.reset(token)

    assert calls == [
        (
            "POST",
            "/admin/staffs/7/photo/upload-url/",
            {"filename": "photo.jpg", "content_type": "image/jpeg", "size": 11},
            None,
        ),
        ("POST", "/admin/staffs/7/photo/confirm/", {"media_id": "media-123"}, None),
    ]
    assert session.request == {
        "method": "PUT",
        "url": signed_url,
        "headers": intent["headers"],
        "data": b"image-bytes",
        "allow_redirects": False,
    }
    assert "X-API-Key" not in session.request["headers"]
    assert result == {"photo_url": "media-123"}
    assert key_contexts == ["business-key", "business-key"]


@pytest.mark.asyncio
async def test_photo_upload_rejects_bad_intent_and_does_not_confirm(monkeypatch):
    calls = []

    async def api_request(method, endpoint, data=None, params=None):
        calls.append(endpoint)
        return {
            "media_id": "media-123",
            "upload_url": "not-a-url",
            "method": "PUT",
            "headers": {},
            "expires_in": 300,
        }

    monkeypatch.setattr(api_utils, "api_request", api_request)
    with pytest.raises(api_utils.APIRequestError) as error:
        await api_utils.api_upload_media(
            "/admin/services/3/photo",
            b"image-bytes",
            "photo.jpg",
            "image/jpeg",
        )

    assert error.value.code == "MEDIA_RESPONSE_INVALID"
    assert calls == ["/admin/services/3/photo/upload-url/"]


@pytest.mark.asyncio
@pytest.mark.parametrize("expires_in", [0, -1, True, float("inf"), "300"])
async def test_photo_upload_rejects_invalid_expiry_before_storage_put(monkeypatch, expires_in):
    calls = []

    async def api_request(_method, endpoint, data=None, params=None):
        calls.append(endpoint)
        return {
            "media_id": "media-123",
            "upload_url": "https://storage.example.test/photo",
            "method": "PUT",
            "headers": {"Content-Type": "image/jpeg"},
            "expires_in": expires_in,
        }

    monkeypatch.setattr(api_utils, "api_request", api_request)
    with pytest.raises(api_utils.APIRequestError) as error:
        await api_utils.api_upload_media(
            "/admin/services/3/photo",
            b"image-bytes",
            "photo.jpg",
            "image/jpeg",
        )

    assert error.value.code == "MEDIA_INTENT_INVALID"
    assert calls == ["/admin/services/3/photo/upload-url/"]


@pytest.mark.asyncio
async def test_photo_upload_failure_stops_before_confirmation(monkeypatch):
    class FailedResponse(FakeResponse):
        status = 403

    session = FakeSession()
    session.response = FailedResponse()
    calls = []

    async def api_request(method, endpoint, data=None, params=None):
        calls.append(endpoint)
        return {
            "media_id": "media-123",
            "upload_url": "https://storage.example.test/photo?signature=secret",
            "method": "PUT",
            "headers": {"Content-Type": "image/jpeg"},
            "expires_in": 300,
        }

    monkeypatch.setattr(api_utils, "api_request", api_request)
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)
    with pytest.raises(api_utils.APIRequestError) as error:
        await api_utils.api_upload_media(
            "/admin/services/3/photo",
            b"image-bytes",
            "photo.jpg",
            "image/jpeg",
        )

    assert error.value.code == "MEDIA_UPLOAD_FAILED"
    assert calls == ["/admin/services/3/photo/upload-url/"]


@pytest.mark.asyncio
async def test_photo_upload_confirmation_failure_is_reported(monkeypatch):
    session = FakeSession()
    calls = []

    async def api_request(method, endpoint, data=None, params=None):
        calls.append(endpoint)
        if endpoint.endswith("/confirm/"):
            raise api_utils.APIRequestError("CONFIRM_FAILED")
        return {
            "media_id": "media-123",
            "upload_url": "https://storage.example.test/photo",
            "method": "PUT",
            "headers": {"Content-Type": "image/jpeg"},
            "expires_in": 300,
        }

    monkeypatch.setattr(api_utils, "api_request", api_request)
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)

    with pytest.raises(api_utils.APIRequestError, match="CONFIRM_FAILED"):
        await api_utils.api_upload_media(
            "/admin/services/3/photo",
            b"image-bytes",
            "photo.jpg",
            "image/jpeg",
        )

    assert calls == [
        "/admin/services/3/photo/upload-url/",
        "/admin/services/3/photo/confirm/",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "module", "state_data", "expected_endpoint"),
    [
        (
            "admin_upload_staff_photo",
            staff_handlers,
            {"staff_id": 7, "staff_name": "Анна", "staff_role": "Мастер"},
            "/admin/staffs/7/photo",
        ),
        (
            "admin_upload_service_photo",
            service_handlers,
            {
                "service_id": 3,
                "service_name": "Стрижка",
                "service_price": 1200,
                "service_duration": 60,
            },
            "/admin/services/3/photo",
        ),
    ],
)
async def test_admin_photo_creation_uploads_through_s3_flow(
    monkeypatch, handler, module, state_data, expected_endpoint
):
    class FakeState:
        def __init__(self):
            self.cleared = False

        async def get_data(self):
            return state_data

        async def clear(self):
            self.cleared = True

    calls = []

    async def download(_message):
        return b"image-bytes", "photo.jpg", "image/jpeg"

    async def upload(endpoint, content, filename, content_type):
        calls.append((endpoint, content, filename, content_type))
        return {"media_id": "media-123"}

    async def flow_reply(*_args):
        return None

    monkeypatch.setattr(module, "download_telegram_photo", download)
    monkeypatch.setattr(module, "api_upload_media", upload)
    monkeypatch.setattr(module, "flow_reply", flow_reply)
    state = FakeState()

    await getattr(module, handler)(object(), state)

    assert calls == [(expected_endpoint, b"image-bytes", "photo.jpg", "image/jpeg")]
    assert state.cleared is True


@pytest.mark.asyncio
async def test_media_download_uses_authenticated_backend_content_endpoint(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(api_utils, "API_URL", "https://api.example.test")
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)
    token = current_api_key.set("business-key")
    try:
        content, filename = await api_utils.api_download_media(
            "/api/v1/media/media-123/download-url/"
        )
    finally:
        current_api_key.reset(token)

    assert session.request == {
        "url": "https://api.example.test/api/v1/media/media-123/content/",
        "headers": {"X-API-Key": "business-key"},
    }
    assert content == b"photo-bytes"
    assert filename == "photo.jpg"


@pytest.mark.asyncio
async def test_media_download_handles_backend_response_without_fetching_s3(monkeypatch):
    sessions = []

    class Session(FakeSession):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            sessions.append(self)

        def get(self, url, **kwargs):
            self.request = {"url": url, **kwargs}
            return self.response

    monkeypatch.setattr(api_utils, "API_URL", "https://api.example.test")
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", Session)
    token = current_api_key.set("business-key")
    try:
        content, _filename = await api_utils.api_download_media("media-123")
    finally:
        current_api_key.reset(token)

    assert content == b"photo-bytes"
    assert len(sessions) == 1
    assert sessions[0].request == {
        "url": "https://api.example.test/api/v1/media/media-123/content/",
        "headers": {"X-API-Key": "business-key"},
    }


@pytest.mark.asyncio
async def test_media_download_rejects_unsupported_backend_content_type(monkeypatch):
    class InvalidTypeResponse(FakeResponse):
        headers = {"Content-Type": "text/plain"}

    session = FakeSession()
    session.response = InvalidTypeResponse()
    monkeypatch.setattr(api_utils, "API_URL", "https://api.example.test")
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)
    with pytest.raises(api_utils.APIRequestError) as error:
        await api_utils.api_download_media("media-123")

    assert error.value.code == "MEDIA_RESPONSE_INVALID"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content_type",
    ["text/plain", "application/json", "image/gif"],
)
async def test_media_download_rejects_unsupported_content_type(
    monkeypatch, content_type
):
    class InvalidTypeResponse(FakeResponse):
        headers = {"Content-Type": content_type}

    session = FakeSession()
    session.response = InvalidTypeResponse()
    monkeypatch.setattr(api_utils, "API_URL", "https://api.example.test")
    monkeypatch.setattr(api_utils.aiohttp, "ClientSession", lambda **kwargs: session)
    with pytest.raises(api_utils.APIRequestError) as error:
        await api_utils.api_download_media("media-123")

    assert error.value.code == "MEDIA_RESPONSE_INVALID"


@pytest.mark.asyncio
async def test_widget_embeds_signed_media_url_without_saving_or_exposing_protected_url(
    monkeypatch,
):
    signed_url = "https://storage.example.test/photo.jpg?signature=secret"
    calls = []

    async def api_request(method, endpoint, data=None, params=None):
        calls.append((method, endpoint))
        return {"url": signed_url, "expires_in": 300}

    class FakeBot:
        def __init__(self):
            self.methods = []

        async def __call__(self, method):
            self.methods.append(method)

    monkeypatch.setattr(api_utils, "api_request", api_request)
    bot = FakeBot()
    flow = {
        "view": "service",
        "service": {
            "id": 3,
            "name": "Стрижка",
            "photo_url": "/api/v1/media/media-123/",
        },
        "staffs": [],
        "chat_id": 42,
        "message_id": 700,
    }

    await widget_handlers._publish_widget_state(bot, flow)

    sent = bot.methods[-1]
    assert isinstance(sent, EditMessageWidgetData)
    chat_data = json.loads(sent.chat_data)
    assert chat_data["service"]["image"] == signed_url
    assert "/api/v1/media/" not in sent.chat_data
    assert flow.get("service_image") is None
    assert signed_url not in repr(flow)
    assert calls == [
        ("GET", "/api/v1/media/media-123/download-url/")
    ]


@pytest.mark.asyncio
async def test_widget_does_not_embed_protected_route_when_signed_url_response_is_invalid(
    monkeypatch,
):
    async def api_request(*_args, **_kwargs):
        return {"url": "https://storage.example.test/photo.jpg"}

    class FakeBot:
        async def __call__(self, method):
            self.method = method

    monkeypatch.setattr(api_utils, "api_request", api_request)
    bot = FakeBot()
    flow = {
        "view": "service",
        "service": {
            "id": 3,
            "name": "Стрижка",
            "photo_url": "/api/v1/media/media-123/download-url/",
        },
        "staffs": [],
        "chat_id": 42,
        "message_id": 700,
    }

    await widget_handlers._publish_widget_state(bot, flow)

    chat_data = json.loads(bot.method.chat_data)
    assert chat_data["service"]["image"] is None
    assert "/api/v1/media/" not in bot.method.chat_data
    assert "service_image" not in flow


def test_customer_cards_include_expected_actions_and_photos():
    service = {
        "id": 3,
        "name": "Стрижка",
        "price": 1200,
        "duration_minutes": 60,
        "description": "Короткое описание",
        "photo_url": "/uploads/services/1/hair.jpg",
    }
    staff = {
        "id": 7,
        "name": "Анна",
        "role": "Мастер",
        "bio": "Опыт 5 лет",
        "photo_url": "/uploads/staffs/1/anna.jpg",
    }

    service_screen = client_ui.service_detail(service, [staff])
    staff_screen = client_ui.staff_detail(service, staff, back="catalog_service:3")
    service_actions = [
        button.callback_data
        for row in service_screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    ]
    staff_actions = [
        button.callback_data
        for row in staff_screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    ]

    assert service_screen.photo_url == service["photo_url"]
    assert "Короткое описание" in service_screen.text
    assert "Ниже представлены мастера" in service_screen.text
    assert "preview_staff:3:7" in service_actions
    assert "choose_booking_staff:3" in service_actions
    assert staff_screen.photo_url == staff["photo_url"]
    assert "Опыт 5 лет" in staff_screen.text
    assert "book_staff:3:7" in staff_actions
    assert "catalog_service:3" in staff_actions


def test_main_menu_offers_all_services():
    screen = client_ui.home("Иван", business_name="Салон")

    callbacks = [
        button.callback_data
        for row in screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    ]

    assert "view_services" in callbacks
    assert "business_about" in callbacks
    assert "Добро пожаловать в Салон" in screen.text


def test_about_business_screen_displays_escaped_name_and_description():
    screen = client_ui.about_business("Салон <центр>", "Красота & уход")
    callbacks = [
        button.callback_data
        for row in screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    ]

    assert "Салон &lt;центр&gt;" in screen.text
    assert "Красота &amp; уход" in screen.text
    assert "back_to_main" in callbacks


@pytest.mark.asyncio
async def test_about_business_handler_uses_business_profile(monkeypatch):
    screens = []

    async def get_profile(*_args):
        return {
            "business_name": "Салон",
            "business_bio": "Описание салона",
        }

    async def show(_message, screen):
        screens.append(screen)

    async def answer():
        return None

    callback = SimpleNamespace(
        message=object(),
        from_user=SimpleNamespace(id=10, first_name="Клиент", username=None),
        answer=answer,
    )
    monkeypatch.setattr(client_handlers, "get_client_profile", get_profile)
    monkeypatch.setattr(client_handlers, "show", show)

    await client_handlers.callback_business_about(callback)

    assert len(screens) == 1
    assert "Салон" in screens[0].text
    assert "Описание салона" in screens[0].text


def test_schedule_and_business_profile_screens_have_settings_actions():
    schedule = admin_ui.schedule_menu(
        {
            "working_time_start": "09:00:00",
            "working_time_end": "18:00:00",
            "break_start": "13:00:00",
            "break_end": "14:00:00",
            "weekend_days": [5, 6],
        },
        "Салон",
    )
    profile = admin_ui.business_profile_screen("Салон", "Стрижки и уход")
    settings = admin_ui.settings_menu()
    panel = admin_ui.panel()
    schedule_actions = {
        button.callback_data
        for row in schedule.markup.inline_keyboard
        for button in row
    }
    settings_actions = {
        button.callback_data
        for row in settings.markup.inline_keyboard
        for button in row
    }
    panel_actions = {
        button.callback_data
        for row in panel.markup.inline_keyboard
        for button in row
    }

    assert "09:00" in schedule.text
    assert "18:00" in schedule.text
    assert "Суббота, Воскресенье" in schedule.text
    assert {
        "admin_edit_working_hours",
        "admin_edit_break",
        "admin_edit_weekend_days",
    }.issubset(schedule_actions)
    assert "admin_business_profile" not in schedule_actions
    assert "admin_edit_reminders" not in schedule_actions
    assert {"admin_business_profile", "admin_edit_reminders"}.issubset(settings_actions)
    assert "admin_settings" in panel_actions
    assert "Стрижки и уход" in profile.text
    profile_actions = {
        button.callback_data
        for row in profile.markup.inline_keyboard
        for button in row
    }
    assert "admin_settings" in profile_actions


@pytest.mark.asyncio
async def test_business_hours_update_sends_patch_and_refreshes_schedule(monkeypatch):
    class FakeState:
        cleared = False

        async def clear(self):
            self.cleared = True

    requests = []
    refreshed = []

    async def api_request(method, endpoint, data=None, **_kwargs):
        requests.append((method, endpoint, data))
        return {}

    async def show_schedule(_message, _user):
        refreshed.append(True)

    monkeypatch.setattr(admin_handlers, "api_request", api_request)
    monkeypatch.setattr(admin_handlers, "_show_schedule", show_schedule)

    message = SimpleNamespace(
        text="08:30 17:30",
        from_user=SimpleNamespace(id=1, first_name="Owner"),
    )
    state = FakeState()

    await admin_handlers.process_business_hours(message, state)

    assert requests == [(
        "PATCH",
        "/admin/business/",
        {"working_hours_start": "08:30", "working_hours_end": "17:30"},
    )]
    assert refreshed == [True]
    assert state.cleared


@pytest.mark.asyncio
async def test_weekend_days_toggle_and_save_patches_selected_days(monkeypatch):
    class FakeState:
        def __init__(self):
            self.data = {"selected_weekend_days": [5]}
            self.cleared = False
            self.current_state = admin_handlers.AdminStates.update_business_weekends.state

        async def get_data(self):
            return self.data

        async def get_state(self):
            return self.current_state

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def clear(self):
            self.cleared = True
            self.current_state = None

    requests = []
    screens = []

    async def api_request(method, endpoint, data=None, **_kwargs):
        requests.append((method, endpoint, data))
        return {}

    async def show(_message, screen):
        screens.append(screen)

    async def show_schedule(_message, _user):
        screens.append(admin_ui.schedule_menu())

    async def answer():
        return None

    state = FakeState()
    message = object()
    toggle = SimpleNamespace(
        data="business_weekend_toggle_6",
        message=message,
        answer=answer,
    )
    monkeypatch.setattr(admin_handlers, "api_request", api_request)
    monkeypatch.setattr(admin_handlers, "show", show)
    monkeypatch.setattr(admin_handlers, "_show_schedule", show_schedule)

    await admin_handlers.admin_toggle_weekend_day(toggle, state)
    assert state.data["selected_weekend_days"] == [5, 6]

    save = SimpleNamespace(
        data="admin_save_weekend_days",
        message=message,
        from_user=SimpleNamespace(id=1, first_name="Owner"),
        answer=answer,
    )
    await admin_handlers.admin_save_weekend_days(save, state)

    assert requests == [("PATCH", "/admin/business/", {"weekend_days": [5, 6]})]
    assert state.cleared
    assert len(screens) == 2


def test_admin_detail_cards_expose_related_records_and_actions():
    staff = {"id": 7, "name": "Анна", "role": "Мастер", "bio": "Опыт 5 лет", "photo_url": "/staff.jpg"}
    service = {
        "id": 3,
        "name": "Стрижка",
        "price": 1200,
        "duration_minutes": 60,
        "description": "Короткое описание",
        "photo_url": "/service.jpg",
    }

    staff_screen = admin_ui.admin_staff_detail(staff, [service])
    service_screen = admin_ui.admin_service_detail(service, [staff])
    staff_confirm = admin_ui.staff_delete_confirm(staff, back="admin_staff_card:7")
    service_confirm = admin_ui.service_delete_confirm(service, back="admin_service_card:3")
    staff_actions = {
        button.callback_data
        for row in staff_screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    }
    service_actions = {
        button.callback_data
        for row in service_screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    }

    assert "Опыт 5 лет" in staff_screen.text
    staff_labels = {
        button.text
        for row in staff_screen.markup.inline_keyboard
        for button in row
    }
    assert "admin_service_card:3" in staff_actions
    assert "replace_staff_photo:7" in staff_actions
    assert "delete_staff_photo:7" in staff_actions
    assert "delete_staff_7" in staff_actions
    assert {
        "edit_staff_field:7:name",
        "edit_staff_field:7:role",
        "edit_staff_field:7:bio",
    }.issubset(staff_actions)
    assert any("Стрижка" in label for label in staff_labels)
    assert "Короткое описание" in service_screen.text
    service_labels = {
        button.text
        for row in service_screen.markup.inline_keyboard
        for button in row
    }
    assert any("Анна" in label for label in service_labels)
    assert "admin_staff_card:7" in service_actions
    assert "replace_service_photo:3" in service_actions
    assert "delete_service_photo:3" in service_actions
    assert "delete_service_3" in service_actions
    staff_confirm_actions = {
        button.callback_data
        for row in staff_confirm.markup.inline_keyboard
        for button in row
    }
    service_confirm_actions = {
        button.callback_data
        for row in service_confirm.markup.inline_keyboard
        for button in row
    }
    assert "admin_staff_card:7" in staff_confirm_actions
    assert "admin_service_card:3" in service_confirm_actions


def test_admin_detail_cards_offer_photo_upload_when_missing():
    staff_screen = admin_ui.admin_staff_detail(
        {"id": 7, "name": "Анна", "role": "Мастер"},
        [],
    )
    service_screen = admin_ui.admin_service_detail(
        {"id": 3, "name": "Стрижка", "price": 1200, "duration_minutes": 60},
        [],
    )

    staff_actions = {
        button.callback_data
        for row in staff_screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    }
    service_actions = {
        button.callback_data
        for row in service_screen.markup.inline_keyboard
        for button in row
        if button.callback_data
    }

    assert "replace_staff_photo:7" in staff_actions
    assert "replace_service_photo:3" in service_actions
    assert "ui_noop" not in staff_actions | service_actions


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "module",
        "handler_name",
        "callback_data",
        "endpoint",
        "record",
        "state_name",
        "record_key",
        "cancel_data",
    ),
    [
        (
            staff_handlers,
            "admin_replace_staff_photo_start",
            "replace_staff_photo:7",
            "/admin/staffs/",
            {"id": 7, "name": "Анна", "photo_url": "/api/v1/media/old"},
            "update_staff_photo",
            "staff_photo_record",
            "cancel_staff_photo_update:7",
        ),
        (
            service_handlers,
            "admin_replace_service_photo_start",
            "replace_service_photo:3",
            "/admin/services/",
            {"id": 3, "name": "Стрижка", "photo_url": "/api/v1/media/old"},
            "update_service_photo",
            "service_photo_record",
            "cancel_service_photo_update:3",
        ),
    ],
)
async def test_photo_replacement_button_requests_photo(
    monkeypatch,
    module,
    handler_name,
    callback_data,
    endpoint,
    record,
    state_name,
    record_key,
    cancel_data,
):
    class FakeState:
        def __init__(self):
            self.data = {}

        async def clear(self):
            self.data.clear()

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, value):
            self.current_state = value

    state = FakeState()
    screens = []

    async def api_request(method, path):
        assert (method, path) == ("GET", endpoint)
        return [record]

    async def show(_message, screen):
        screens.append(screen)

    async def answer():
        return None

    callback = SimpleNamespace(
        data=callback_data,
        message=SimpleNamespace(message_id=55, photo=[object()]),
        answer=answer,
    )
    monkeypatch.setattr(module, "api_request", api_request)
    monkeypatch.setattr(module, "show", show)

    await getattr(module, handler_name)(callback, state)

    assert state.current_state == getattr(module.AdminStates, state_name)
    assert state.data[record_key] == record
    assert state.data["ui_msg_id"] == 55
    assert state.data["ui_msg_is_photo"] is True
    assert len(screens) == 1
    assert any(
        button.callback_data == cancel_data
        for row in screens[0].markup.inline_keyboard
        for button in row
    )
    assert screens[0].photo_url == record["photo_url"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    (
        "module",
        "handler_name",
        "record_key",
        "id_key",
        "record",
        "expected_endpoint",
        "card_helper",
    ),
    [
        (
            staff_handlers,
            "admin_upload_replacement_staff_photo",
            "staff_photo_record",
            "staff_id",
            {"id": 7, "name": "Анна", "role": "Мастер", "photo_url": "/api/v1/media/new"},
            "/admin/staffs/7/photo",
            "_staff_card_screen",
        ),
        (
            service_handlers,
            "admin_upload_replacement_service_photo",
            "service_photo_record",
            "service_id",
            {
                "id": 3,
                "name": "Стрижка",
                "price": 1200,
                "duration_minutes": 60,
                "photo_url": "/api/v1/media/new",
            },
            "/admin/services/3/photo",
            "_service_card_screen",
        ),
    ],
)
async def test_photo_replacement_uploads_and_refreshes_card(
    monkeypatch,
    module,
    handler_name,
    record_key,
    id_key,
    record,
    expected_endpoint,
    card_helper,
):
    class FakeState:
        def __init__(self):
            self.data = {
                id_key: record["id"],
                record_key: record,
                "ui_msg_id": 55,
                "ui_msg_is_photo": True,
            }
            self.cleared = False

        async def get_data(self):
            return self.data

        async def clear(self):
            self.cleared = True

    state = FakeState()
    calls = []
    screens = []
    result_screen = Screen("Updated card")

    async def download(_message):
        return b"new-photo", "new.jpg", "image/jpeg"

    async def upload(endpoint, content, filename, content_type):
        calls.append((endpoint, content, filename, content_type))

    async def load_card(*_args):
        return result_screen

    async def flow_reply(_message, _state, screen):
        screens.append(screen)

    monkeypatch.setattr(module, "download_telegram_photo", download)
    monkeypatch.setattr(module, "api_upload_media", upload)
    monkeypatch.setattr(module, card_helper, load_card)
    monkeypatch.setattr(module, "flow_reply", flow_reply)

    await getattr(module, handler_name)(SimpleNamespace(), state)

    assert calls == [(expected_endpoint, b"new-photo", "new.jpg", "image/jpeg")]
    assert screens == [result_screen]
    assert state.cleared


@pytest.mark.asyncio
async def test_admin_staff_card_loads_services_assigned_to_staff(monkeypatch):
    requests = []
    screens = []

    async def api_request(method, endpoint):
        requests.append((method, endpoint))
        if endpoint == "/admin/staffs/":
            return [{"id": 7, "name": "Анна", "role": "Мастер", "bio": "Опыт", "photo_url": None}]
        if endpoint == "/admin/services/":
            return [
                {"id": 3, "name": "Стрижка", "price": 1200, "duration_minutes": 60},
                {"id": 4, "name": "Окрашивание", "price": 3000, "duration_minutes": 120},
            ]
        if endpoint.endswith("/3/staffs/"):
            return [{"id": 7, "name": "Анна"}]
        if endpoint.endswith("/4/staffs/"):
            return [{"id": 8, "name": "Ольга"}]
        raise AssertionError(f"Unexpected endpoint: {endpoint}")

    async def show(_message, screen):
        screens.append(screen)

    async def answer():
        return None

    callback = SimpleNamespace(
        data="admin_staff_card:7",
        message=object(),
        answer=answer,
    )
    monkeypatch.setattr(staff_handlers, "api_request", api_request)
    monkeypatch.setattr(staff_handlers, "show", show)

    await staff_handlers.admin_show_staff_card(callback)

    assert requests == [
        ("GET", "/admin/staffs/"),
        ("GET", "/admin/services/"),
        ("GET", "/api/v1/services/3/staffs/"),
        ("GET", "/api/v1/services/4/staffs/"),
    ]
    assert len(screens) == 1
    staff_labels = {
        button.text
        for row in screens[0].markup.inline_keyboard
        for button in row
    }
    assert any("Стрижка" in label for label in staff_labels)
    assert not any("Окрашивание" in label for label in staff_labels)


@pytest.mark.asyncio
async def test_staff_edit_patches_selected_field_and_refreshes_card(monkeypatch):
    class FakeState:
        def __init__(self):
            self.data = {
                "edit_staff_id": 7,
                "edit_staff_field": "bio",
                "edit_staff_record": {"id": 7, "name": "Анна", "bio": "Старое описание"},
            }
            self.cleared = False

        async def get_data(self):
            return self.data

        async def clear(self):
            self.cleared = True
            self.data = {}

    requests = []
    refreshed = []
    screens = []

    async def api_request(method, endpoint, data=None):
        requests.append((method, endpoint, data))

    async def staff_card_screen(staff_id, missing_message):
        refreshed.append((staff_id, missing_message))
        return Screen("Обновлённая карточка")

    async def flow_reply(_message, _state, screen):
        screens.append(screen)

    state = FakeState()
    message = SimpleNamespace(text="-")
    monkeypatch.setattr(staff_handlers, "api_request", api_request)
    monkeypatch.setattr(staff_handlers, "_staff_card_screen", staff_card_screen)
    monkeypatch.setattr(staff_handlers, "flow_reply", flow_reply)

    await staff_handlers.admin_edit_staff_value(message, state)

    assert requests == [("PATCH", "/admin/staff/7", {"bio": None})]
    assert refreshed == [(7, "Сотрудник не найден после обновления")]
    assert screens == [Screen("Обновлённая карточка")]
    assert state.cleared


@pytest.mark.asyncio
async def test_day_widget_telegram_api_failure_is_visible_to_admin(monkeypatch):
    from bot.handlers import admin as admin_handlers

    error = TelegramBadRequest(
        method=SendWidget(chat_id=42, html="<p>x</p>", caption="Обзор", chat_data="{}"),
        message="Bad Request: method is not available",
    )
    screens = []
    answers = []

    async def start_widget(*_args):
        raise error

    async def show(_message, screen):
        screens.append(screen)

    async def answer():
        answers.append(True)

    callback = SimpleNamespace(
        message=object(),
        from_user=SimpleNamespace(id=42),
        answer=answer,
    )
    monkeypatch.setattr(admin_handlers, "start_admin_day_widget", start_widget)
    monkeypatch.setattr(admin_handlers, "show", show)

    await admin_handlers.admin_day_grid(callback, object())

    assert answers == [True]
    assert len(screens) == 1
    assert "Telegram не смог открыть виджет" in screens[0].text


@pytest.mark.asyncio
async def test_staff_service_selection_starts_with_existing_assignments(monkeypatch):
    class FakeState:
        def __init__(self):
            self.data = {}

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

    requests = []
    screens = []

    async def api_request(method, endpoint):
        requests.append((method, endpoint))
        if endpoint == "/admin/services/":
            return [
                {"id": 3, "name": "Стрижка", "price": 1200},
                {"id": 4, "name": "Окрашивание", "price": 3000},
            ]
        if endpoint.endswith("/3/staffs/"):
            return [{"id": 7, "name": "Анна"}]
        if endpoint.endswith("/4/staffs/"):
            return []
        raise AssertionError(f"Unexpected endpoint: {endpoint}")

    async def show(_message, screen):
        screens.append(screen)

    async def answer():
        return None

    callback = SimpleNamespace(
        data="assign_staff_7",
        message=object(),
        answer=answer,
    )
    state = FakeState()
    monkeypatch.setattr(staff_handlers, "api_request", api_request)
    monkeypatch.setattr(staff_handlers, "show", show)

    await staff_handlers.admin_assign_services_select(callback, state)

    assert requests == [
        ("GET", "/admin/services/"),
        ("GET", "/api/v1/services/3/staffs/"),
        ("GET", "/api/v1/services/4/staffs/"),
    ]
    assert state.data["selected_services"] == [3]
    assert state.data["original_services"] == [3]
    buttons = [
        button.text
        for row in screens[0].markup.inline_keyboard
        for button in row
    ]
    assert any(label.startswith("✓") and "Стрижка" in label for label in buttons)
    assert any("Окрашивание" in label and not label.startswith("✓") for label in buttons)


@pytest.mark.asyncio
async def test_save_staff_services_only_applies_assignment_delta(monkeypatch):
    class FakeState:
        def __init__(self):
            self.data = {
                "staff_id": 7,
                "selected_services": [4, 5],
                "original_services": [3, 4],
            }
            self.cleared = False

        async def get_data(self):
            return self.data

        async def clear(self):
            self.cleared = True

    requests = []
    screens = []

    async def get_profile(*_args):
        return {"client": {"business_id": 17}}

    async def api_request(method, endpoint, payload=None):
        requests.append((method, endpoint, payload))
        return {}

    async def show(_message, screen):
        screens.append(screen)

    async def answer():
        return None

    callback = SimpleNamespace(
        data="save_staff_services",
        message=object(),
        from_user=SimpleNamespace(id=4, first_name="Owner", username=None),
        answer=answer,
    )
    state = FakeState()
    monkeypatch.setattr(staff_handlers, "get_client_profile", get_profile)
    monkeypatch.setattr(staff_handlers, "api_request", api_request)
    monkeypatch.setattr(staff_handlers, "show", show)

    await staff_handlers.admin_save_staff_services(callback, state)

    assert requests == [
        ("DELETE", "/admin/staff-service/7/3", None),
        (
            "POST",
            "/admin/staff-service/",
            {"staff_id": 7, "service_id": 5, "business_id": 17},
        ),
    ]
    assert state.cleared
    assert len(screens) == 1


@pytest.mark.asyncio
async def test_show_sends_photo_bytes_and_removes_previous_text(monkeypatch):
    async def download_photo(_photo_url):
        return b"photo-bytes", "service.jpg"

    monkeypatch.setattr(api_utils, "api_download_media", download_photo)

    class FakeMessage:
        photo = None

        def __init__(self):
            self.sent_photo = None
            self.deleted = False

        async def answer_photo(self, **kwargs):
            self.sent_photo = kwargs

        async def delete(self):
            self.deleted = True

    message = FakeMessage()
    await show(message, Screen("<b>Услуга</b>", photo_url="/uploads/service.jpg"))

    assert message.sent_photo["photo"].data == b"photo-bytes"
    assert message.sent_photo["photo"].filename == "service.jpg"
    assert message.sent_photo["caption"] == "<b>Услуга</b>"
    assert message.deleted


@pytest.mark.asyncio
async def test_download_telegram_photo_uses_largest_supported_file():
    class FakeBot:
        async def get_file(self, file_id):
            assert file_id == "largest-photo"
            return SimpleNamespace(file_path="photos/file.jpg")

        async def download_file(self, file_path, destination):
            assert file_path == "photos/file.jpg"
            destination.write(b"image-bytes")
            return destination

    message = SimpleNamespace(
        photo=[
            SimpleNamespace(file_id="small-photo", file_size=10),
            SimpleNamespace(file_id="largest-photo", file_size=100),
        ],
        bot=FakeBot(),
    )
    content, filename, content_type = await download_telegram_photo(message)

    assert content == b"image-bytes"
    assert filename == "photo.jpg"
    assert content_type == "image/jpeg"


@pytest.mark.asyncio
async def test_download_telegram_photo_rejects_files_over_limit():
    message = SimpleNamespace(
        photo=[SimpleNamespace(file_id="too-large", file_size=MAX_PHOTO_SIZE + 1)],
        bot=None,
    )

    with pytest.raises(ValueError, match="5 МиБ"):
        await download_telegram_photo(message)


@pytest.mark.asyncio
async def test_staff_creation_includes_bio_and_enters_photo_state(monkeypatch):
    class FakeState:
        def __init__(self):
            self.data = {"staff_name": "Анна", "staff_role": "Мастер"}
            self.current_state = None

        async def get_data(self):
            return self.data

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, state):
            self.current_state = state

    sent = {}

    async def get_profile(*_args):
        return {"client": {"business_id": 17}}

    async def api_request(method, endpoint, payload):
        sent.update(method=method, endpoint=endpoint, payload=payload)
        return {"id": 29}

    monkeypatch.setattr(staff_handlers, "get_client_profile", get_profile)
    monkeypatch.setattr(staff_handlers, "api_request", api_request)
    state = FakeState()

    screen, waiting_for_photo = await staff_handlers._create_staff(
        SimpleNamespace(id=4, first_name="Owner", username=None),
        state,
        "Опыт 5 лет",
    )

    assert sent["method"] == "POST"
    assert sent["endpoint"] == "/admin/staff/"
    assert sent["payload"]["bio"] == "Опыт 5 лет"
    assert sent["payload"]["business_id"] == 17
    assert waiting_for_photo
    assert state.data["staff_id"] == 29
    assert state.current_state == staff_handlers.AdminStates.add_staff_photo
    assert "фотографию" in screen.text


@pytest.mark.asyncio
async def test_service_creation_keeps_returned_id_for_photo_upload(monkeypatch):
    class FakeState:
        def __init__(self):
            self.data = {
                "service_name": "Стрижка",
                "service_price": 1200,
                "service_duration": 60,
            }
            self.current_state = None

        async def get_data(self):
            return self.data

        async def update_data(self, **kwargs):
            self.data.update(kwargs)

        async def set_state(self, state):
            self.current_state = state

    sent = {}

    async def get_profile(*_args):
        return {"client": {"business_id": 17}}

    async def api_request(method, endpoint, payload):
        sent.update(method=method, endpoint=endpoint, payload=payload)
        return {"id": 31}

    monkeypatch.setattr(service_handlers, "get_client_profile", get_profile)
    monkeypatch.setattr(service_handlers, "api_request", api_request)
    state = FakeState()

    screen, waiting_for_photo = await service_handlers._create_service(
        SimpleNamespace(id=4, first_name="Owner", username=None),
        state,
        "Описание",
    )

    assert sent["method"] == "POST"
    assert sent["endpoint"] == "/admin/service/"
    assert sent["payload"]["description"] == "Описание"
    assert sent["payload"]["business_id"] == 17
    assert waiting_for_photo
    assert state.data["service_id"] == 31
    assert state.current_state == service_handlers.AdminStates.add_service_photo
    assert "фотографию" in screen.text


@pytest.mark.asyncio
async def test_staff_photo_delete_calls_endpoint_and_refreshes_card(monkeypatch):
    requests = []
    screens = []

    async def api_request(method, endpoint):
        requests.append((method, endpoint))
        if endpoint == "/admin/staffs/":
            return [{"id": 29, "name": "Анна", "role": "Мастер", "photo_url": None}]
        if endpoint == "/admin/services/":
            return [{"id": 31, "name": "Стрижка", "price": 1200, "duration_minutes": 60}]
        if endpoint == "/api/v1/services/31/staffs/":
            return [{"id": 29, "name": "Анна"}]
        return {"id": 29, "photo_url": None}

    async def show(_message, screen):
        screens.append(screen)

    callback = SimpleNamespace(
        data="delete_staff_photo:29",
        message=object(),
        answer=lambda: None,
    )
    async def answer():
        return None
    callback.answer = answer

    monkeypatch.setattr(staff_handlers, "api_request", api_request)
    monkeypatch.setattr(staff_handlers, "show", show)

    await staff_handlers.admin_delete_staff_photo(callback)

    assert requests == [
        ("DELETE", "/admin/staffs/29/photo"),
        ("GET", "/admin/staffs/"),
        ("GET", "/admin/services/"),
        ("GET", "/api/v1/services/31/staffs/"),
    ]
    assert len(screens) == 1
    staff_buttons = [
        button.text
        for row in screens[0].markup.inline_keyboard
        for button in row
    ]
    assert "Добавить фотографию" in staff_buttons
    assert screens[0].photo_url is None


@pytest.mark.asyncio
async def test_service_photo_delete_calls_endpoint_and_refreshes_card(monkeypatch):
    requests = []
    screens = []

    async def api_request(method, endpoint):
        requests.append((method, endpoint))
        if endpoint == "/admin/services/":
            return [{
                "id": 31,
                "name": "Стрижка",
                "price": 1200,
                "duration_minutes": 60,
                "photo_url": None,
            }]
        if endpoint == "/api/v1/services/31/staffs/":
            return []
        return {"id": 31, "photo_url": None}

    async def show(_message, screen):
        screens.append(screen)

    async def answer():
        return None

    callback = SimpleNamespace(
        data="delete_service_photo:31",
        message=object(),
        answer=answer,
    )
    monkeypatch.setattr(service_handlers, "api_request", api_request)
    monkeypatch.setattr(service_handlers, "show", show)

    await service_handlers.admin_delete_service_photo(callback)

    assert requests == [
        ("DELETE", "/admin/services/31/photo"),
        ("GET", "/admin/services/"),
        ("GET", "/api/v1/services/31/staffs/"),
    ]
    assert len(screens) == 1
    service_buttons = [
        button.text
        for row in screens[0].markup.inline_keyboard
        for button in row
    ]
    assert "Добавить фотографию" in service_buttons
    assert screens[0].photo_url is None
