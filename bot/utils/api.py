import asyncio
import math
import mimetypes
import re
from pathlib import PurePosixPath
from urllib.parse import quote, urljoin, urlsplit

import aiohttp
import httpx

# Конфигурация
from bot.config.config import bot_config
from bot.utils.context import current_api_key
from bot.utils.logger import logger

API_URL = bot_config.api_url
MAX_TELEGRAM_DOCUMENT_BYTES = 45 * 1024 * 1024
_MEDIA_ID_PATH = re.compile(r"^/api/v1/media/([^/]+)(?:/download-url)?/?$")
_http_client: aiohttp.ClientSession | None = None
_runtime_http_client: httpx.AsyncClient | None = None


def get_http_client() -> aiohttp.ClientSession:
    global _http_client
    if _http_client is None or getattr(_http_client, "closed", False):
        _http_client = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=30)
        )
    return _http_client


def get_runtime_http_client() -> httpx.AsyncClient:
    global _runtime_http_client
    if _runtime_http_client is None or _runtime_http_client.is_closed:
        _runtime_http_client = httpx.AsyncClient(timeout=httpx.Timeout(10))
    return _runtime_http_client


async def close_http_client() -> None:
    global _http_client, _runtime_http_client
    http_client = _http_client
    runtime_http_client = _runtime_http_client
    _http_client = None
    _runtime_http_client = None
    if http_client is not None and not getattr(http_client, "closed", True):
        close_method = getattr(http_client, "aclose", None)
        if close_method is None:
            close_method = getattr(http_client, "close", None)
        if close_method is not None:
            result = close_method()
            if hasattr(result, "__await__"):
                await result
    if runtime_http_client is not None and not runtime_http_client.is_closed:
        await runtime_http_client.aclose()


class SubscriptionInactiveError(Exception):
    """Исключение для неактивной подписки"""
    def __init__(self, message: str, business_id: int = None):
        self.message = message
        self.business_id = business_id
        super().__init__(self.message)


class APIRequestError(Exception):
    """A classified backend/API failure intended for user-facing handling."""

    def __init__(self, code: str, message: str | None = None, *, status: int | None = None):
        self.code = code
        self.status = status
        self.message = message or code
        super().__init__(self.message)


async def _handle_api_response(
    response: aiohttp.ClientResponse,
    expected_statuses: tuple[int, ...] = (200,),
):
    if response.status == 429:
        logger.warning(f"Rate limit exceeded for {response.url}")
        raise APIRequestError("RATE_LIMIT", status=response.status)
    if response.status == 401:
        logger.error(f"Unauthorized request to {response.url}")
        raise APIRequestError("UNAUTHORIZED", status=response.status)
    if response.status == 404:
        logger.warning(f"Resource not found: {response.url}")
        raise APIRequestError("NOT_FOUND", status=response.status)
    if response.status >= 500:
        logger.error(f"Server error {response.status} for {response.url}")
        raise APIRequestError("SERVER_ERROR", status=response.status)
    if response.status == 403:
        try:
            error_data = await response.json()
            # Проверяем структуру: {"detail": {"error": ...}} или {"error": ...}
            if isinstance(error_data, dict):
                detail = error_data.get("detail", error_data)
                if isinstance(detail, dict) and detail.get("error") == "subscription_inactive":
                    logger.warning(f"Subscription inactive for {response.url}")
                    business_id = detail.get("business_id")
                    raise SubscriptionInactiveError(
                        detail.get("message", "Подписка неактивна"),
                        business_id=business_id
                    )
        except SubscriptionInactiveError:
            raise
        except (ValueError, aiohttp.ContentTypeError):
            pass

        error_text = await response.text()
        logger.warning(f"Forbidden access to {response.url}: {error_text}")
        raise APIRequestError("FORBIDDEN", status=response.status)
    
    if response.status not in expected_statuses:
        error_text = await response.text()
        logger.error(f"API error {response.status} for {response.url}: {error_text}")
        raise APIRequestError("API_ERROR", status=response.status)


async def api_request(
    method: str,
    endpoint: str,
    data: dict = None,
    params: dict = None,
    api_key: str | None = None,
    headers: dict[str, str] | None = None,
    expected_statuses: tuple[int, ...] = (200,),
):
    """
    Выполняет запрос к API с улучшенной обработкой ошибок.
    
    Args:
        method: HTTP метод (GET, POST, PATCH, DELETE)
        endpoint: API endpoint
        data: Данные для отправки
        params: Query параметры
        api_key: Ключ для конкретного бота/бизнеса
        headers: Дополнительные заголовки запроса
        expected_statuses: Успешные HTTP статусы для конкретного endpoint
        
    Returns:
        JSON ответ от API
        
    Raises:
        SubscriptionInactiveError: Когда подписка бизнеса неактивна
        Exception: При других ошибках сети, таймауте или ошибках API
    """
    method = method.upper()
    if method not in {"GET", "POST", "PATCH", "DELETE"}:
        raise ValueError(f"Unsupported HTTP method: {method}")

    api_key = api_key or current_api_key.get()
    # Не добавляем заголовок, если api_key отсутствует; приводим к str, чтобы aiohttp не падал
    request_headers = dict(headers or {})
    if api_key is not None:
        request_headers["X-API-Key"] = str(api_key)
    url = f"{API_URL}{endpoint}"
    
    session = get_http_client()
    try:
        if method == "GET":
            async with session.get(
                url, headers=request_headers, params=(params or data)
            ) as response:
                await _handle_api_response(response, expected_statuses)
                return await response.json()

        elif method == "POST":
            async with session.post(
                url, headers=request_headers, json=data, params=params
            ) as response:
                await _handle_api_response(response, expected_statuses)
                return await response.json()

        elif method == "PATCH":
            async with session.patch(
                url, headers=request_headers, json=data, params=params
            ) as response:
                await _handle_api_response(response, expected_statuses)
                return await response.json()

        elif method == "DELETE":
            async with session.delete(url, headers=request_headers) as response:
                await _handle_api_response(response, expected_statuses)
                return await response.json()

    except asyncio.TimeoutError:
        logger.error(f"Timeout error for {method} {endpoint}")
        raise APIRequestError("TIMEOUT")
    except aiohttp.ClientConnectorError as e:
        logger.error(f"Connection error for {method} {endpoint}: {str(e)}")
        raise APIRequestError("CONNECTION_ERROR", str(e))
    except aiohttp.ClientError as e:
        logger.error(f"Client error for {method} {endpoint}: {str(e)}")
        raise APIRequestError("CLIENT_ERROR", str(e))

    except SubscriptionInactiveError:
        # Пробрасываем исключение о неактивной подписке дальше
        raise
    except Exception as e:
        # Если это уже наше исключение, пробрасываем дальше
        if isinstance(e, APIRequestError):
            raise
        # Неожиданная ошибка
        logger.error(f"Unexpected error in api_request for {method} {endpoint}: {str(e)}")
        raise APIRequestError("UNEXPECTED_ERROR", str(e))


async def api_upload_file(
    endpoint: str,
    file_content: bytes,
    filename: str,
    content_type: str,
    api_key: str | None = None,
) -> dict:
    """Upload a file using the authenticated multipart API."""
    api_key = api_key or current_api_key.get()
    headers = {"X-API-Key": str(api_key)} if api_key is not None else {}
    form = aiohttp.FormData()
    form.add_field(
        "file", file_content, filename=filename, content_type=content_type
    )
    url = f"{API_URL}{endpoint}"

    try:
        session = get_http_client()
        async with session.post(url, headers=headers, data=form) as response:
            await _handle_api_response(response)
            return await response.json()
    except SubscriptionInactiveError:
        raise
    except TimeoutError as exc:
        logger.error("Timeout uploading file to %s", endpoint)
        raise APIRequestError("TIMEOUT") from exc
    except aiohttp.ClientConnectorError as exc:
        logger.error(
            "Connection error uploading file to %s: %s", endpoint, str(exc)
        )
        raise APIRequestError("CONNECTION_ERROR", str(exc)) from exc
    except aiohttp.ClientError as exc:
        logger.error("Client error uploading file to %s: %s", endpoint, str(exc))
        raise APIRequestError("CLIENT_ERROR", str(exc)) from exc
    except APIRequestError:
        raise


def _validated_direct_url(value: object, *, operation: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise APIRequestError("MEDIA_RESPONSE_INVALID", f"{operation} URL is missing")
    url = value.strip()
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError as exc:
        raise APIRequestError(
            "MEDIA_RESPONSE_INVALID", f"{operation} URL is invalid"
        ) from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise APIRequestError("MEDIA_RESPONSE_INVALID", f"{operation} URL is invalid")
    return url


def _valid_media_expiry(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return (
        value > 0
        if isinstance(value, int)
        else math.isfinite(value) and value > 0
    )


def _media_id_from_reference(reference: object) -> str | None:
    if isinstance(reference, dict):
        for key in ("photo_media_id", "media_id"):
            value = reference.get(key)
            if (
                isinstance(value, (str, int))
                and not isinstance(value, bool)
                and str(value).strip()
            ):
                return str(value).strip()
        reference = reference.get("photo_url")
    if isinstance(reference, int) and not isinstance(reference, bool):
        return str(reference)
    if not isinstance(reference, str) or not reference.strip():
        return None

    reference = reference.strip()
    try:
        parsed = urlsplit(reference)
    except ValueError:
        return None
    match = _MEDIA_ID_PATH.fullmatch(parsed.path)
    if match:
        return match.group(1)
    if reference.startswith("media:") and reference[6:].strip():
        return reference[6:].strip()
    if (
        parsed.scheme
        or "/" in reference
        or "." in reference
        or reference.startswith(".")
    ):
        return None
    return reference


def photo_reference(record: dict) -> object:
    """Return whichever photo reference shape the Backend currently exposes."""
    for key in ("photo_media_id", "media_id", "photo_url"):
        value = record.get(key)
        if value:
            return value
    return None


async def api_get_media_download_url(media_reference: object) -> str:
    """Get a short-lived media URL through the authenticated Backend API."""
    media_id = _media_id_from_reference(media_reference)
    if media_id is None:
        raise APIRequestError("MEDIA_RESPONSE_INVALID", "Media identifier is missing")
    response = await api_request(
        "GET",
        f"/api/v1/media/{quote(media_id, safe='')}/download-url/",
    )
    if not isinstance(response, dict):
        raise APIRequestError(
            "MEDIA_RESPONSE_INVALID", "Download URL response is invalid"
        )
    if not _valid_media_expiry(response.get("expires_in")):
        raise APIRequestError(
            "MEDIA_RESPONSE_INVALID", "Download URL expiry is invalid"
        )
    return _validated_direct_url(response.get("url"), operation="Download")


async def api_get_media_content(media_id: str) -> tuple[bytes, str]:
    from bot.utils.media import MAX_PHOTO_SIZE

    url = f"{API_URL}/api/v1/media/{quote(media_id, safe='')}/content/"
    api_key = current_api_key.get()
    headers = {"X-API-Key": str(api_key)} if api_key is not None else {}
    content = bytearray()

    try:
        session = get_http_client()
        async with session.get(url, headers=headers) as response:
            await _handle_api_response(response)
            content_type = (
                response.headers.get("Content-Type", "").split(";", 1)[0].strip()
            )
            if content_type not in {"image/jpeg", "image/png", "image/webp"}:
                raise APIRequestError(
                    "MEDIA_RESPONSE_INVALID",
                    "Backend returned an unsupported image content type",
                )
            if (
                response.content_length is not None
                and response.content_length > MAX_PHOTO_SIZE
            ):
                raise APIRequestError(
                    "MEDIA_TOO_LARGE", "Photo exceeds the 5 MiB limit"
                )
            async for chunk in response.content.iter_chunked(64 * 1024):
                if len(content) + len(chunk) > MAX_PHOTO_SIZE:
                    raise APIRequestError(
                        "MEDIA_TOO_LARGE", "Photo exceeds the 5 MiB limit"
                    )
                content.extend(chunk)
            if not content:
                raise APIRequestError(
                    "MEDIA_DOWNLOAD_FAILED", "Backend returned an empty photo"
                )
            extension = mimetypes.guess_extension(content_type) or ".jpg"
            return bytes(content), f"photo{extension}"
    except TimeoutError as exc:
        raise APIRequestError("TIMEOUT", "Photo download timed out") from exc
    except aiohttp.ClientError as exc:
        raise APIRequestError(
            "MEDIA_DOWNLOAD_FAILED", "Could not download photo"
        ) from exc


async def api_upload_media(
    endpoint: str,
    file_content: bytes,
    filename: str,
    content_type: str,
) -> dict:
    """Request an upload intent, PUT bytes to storage, then confirm the media."""
    from bot.utils.media import MAX_PHOTO_SIZE

    if not isinstance(file_content, bytes) or not file_content:
        raise APIRequestError("MEDIA_UPLOAD_INVALID", "Photo content is empty")
    if len(file_content) > MAX_PHOTO_SIZE:
        raise APIRequestError("MEDIA_TOO_LARGE", "Photo exceeds the 5 MiB limit")
    intent = await api_request(
        "POST",
        f"{endpoint.rstrip('/')}/upload-url/",
        {
            "filename": filename,
            "content_type": content_type,
            "size": len(file_content),
        },
    )
    if not isinstance(intent, dict):
        raise APIRequestError(
            "MEDIA_INTENT_INVALID", "Upload intent response is invalid"
        )

    media_id = intent.get("media_id")
    if (
        not isinstance(media_id, (str, int))
        or isinstance(media_id, bool)
        or not str(media_id).strip()
    ):
        raise APIRequestError(
            "MEDIA_INTENT_INVALID", "Upload intent has no media identifier"
        )
    upload_url = _validated_direct_url(intent.get("upload_url"), operation="Upload")
    if intent.get("method") != "PUT":
        raise APIRequestError(
            "MEDIA_INTENT_INVALID", "Upload intent method must be PUT"
        )
    upload_headers = intent.get("headers")
    if not isinstance(upload_headers, dict) or any(
        not isinstance(name, str)
        or not name.strip()
        or not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name)
        or not isinstance(value, str)
        or "\r" in name
        or "\n" in name
        or "\r" in value
        or "\n" in value
        for name, value in upload_headers.items()
    ):
        raise APIRequestError(
            "MEDIA_INTENT_INVALID", "Upload intent headers are invalid"
        )
    if any(name.strip().lower() == "x-api-key" for name in upload_headers):
        raise APIRequestError(
            "MEDIA_INTENT_INVALID", "Upload intent contains a forbidden header"
        )
    expires_in = intent.get("expires_in")
    if not _valid_media_expiry(expires_in):
        raise APIRequestError("MEDIA_INTENT_INVALID", "Upload intent expiry is invalid")

    try:
        session = get_http_client()
        async with session.put(
            upload_url,
            headers=upload_headers,
            data=file_content,
            allow_redirects=False,
        ) as response:
            if not 200 <= response.status < 300:
                raise APIRequestError(
                    "MEDIA_UPLOAD_FAILED", "Storage rejected the photo upload"
                )
    except TimeoutError as exc:
        raise APIRequestError("TIMEOUT", "Photo upload timed out") from exc
    except aiohttp.ClientError as exc:
        raise APIRequestError(
            "MEDIA_UPLOAD_FAILED", "Could not upload photo to storage"
        ) from exc

    confirmation = await api_request(
        "POST",
        f"{endpoint.rstrip('/')}/confirm/",
        {"media_id": media_id},
    )
    return confirmation if isinstance(confirmation, dict) else {}


async def _fetch_direct_media(url: str) -> tuple[bytes, str]:
    from bot.utils.media import MAX_PHOTO_SIZE

    try:
        session = get_http_client()
        async with session.get(url) as response:
            if not 200 <= response.status < 300:
                raise APIRequestError(
                    "MEDIA_DOWNLOAD_FAILED",
                    "Storage rejected the photo download",
                )
            if (
                response.content_length is not None
                and response.content_length > MAX_PHOTO_SIZE
            ):
                raise APIRequestError(
                    "MEDIA_TOO_LARGE", "Photo exceeds the 5 MiB limit"
                )
            content = bytearray()
            async for chunk in response.content.iter_chunked(64 * 1024):
                if len(content) + len(chunk) > MAX_PHOTO_SIZE:
                    raise APIRequestError(
                        "MEDIA_TOO_LARGE", "Photo exceeds the 5 MiB limit"
                    )
                content.extend(chunk)
            if not content:
                raise APIRequestError(
                    "MEDIA_DOWNLOAD_FAILED", "Storage returned an empty photo"
                )

            filename = PurePosixPath(urlsplit(url).path).name or ""
            if not filename or not PurePosixPath(filename).suffix:
                content_type = (
                    response.headers.get("Content-Type", "")
                    .split(";", 1)[0]
                    .strip()
                )
                extension = mimetypes.guess_extension(content_type) or ".jpg"
                filename = f"photo{extension}"
            return bytes(content), filename
    except TimeoutError as exc:
        raise APIRequestError("TIMEOUT", "Photo download timed out") from exc
    except aiohttp.ClientError as exc:
        raise APIRequestError(
            "MEDIA_DOWNLOAD_FAILED", "Could not download photo"
        ) from exc


async def api_media_widget_url(media_reference: object) -> str | None:
    """Return a short-lived widget image URL without retaining it in flow state."""
    if not media_reference:
        return None
    if isinstance(media_reference, dict) and not any(
        media_reference.get(key) for key in ("photo_url", "photo_media_id", "media_id")
    ):
        return None
    if _media_id_from_reference(media_reference) is not None:
        return await api_get_media_download_url(media_reference)
    return _validated_direct_url(
        absolute_media_url(str(media_reference)),
        operation="Media",
    )


async def api_download_media(photo_reference: object) -> tuple[bytes, str]:
    """Fetch private photos through Backend and preserve legacy URL support."""
    if not photo_reference:
        raise APIRequestError("MEDIA_RESPONSE_INVALID", "Photo URL is missing")
    media_id = _media_id_from_reference(photo_reference)
    if media_id is not None:
        return await api_get_media_content(media_id)
    if not isinstance(photo_reference, str):
        raise APIRequestError("MEDIA_RESPONSE_INVALID", "Photo URL is invalid")
    url = _validated_direct_url(
        absolute_media_url(photo_reference),
        operation="Media",
    )

    return await _fetch_direct_media(url)


async def api_download_file(
    endpoint: str,
    params: dict | None = None,
    api_key: str | None = None,
) -> bytes:
    """Download an authenticated export without buffering an unbounded response."""
    api_key = api_key or current_api_key.get()
    headers = {"X-API-Key": str(api_key)} if api_key is not None else {}
    url = f"{API_URL}{endpoint}"
    content = bytearray()

    try:
        session = get_http_client()
        async with session.get(
            url,
            headers=headers,
            params=params,
            timeout=aiohttp.ClientTimeout(total=120),
        ) as response:
            await _handle_api_response(response)
            if (
                response.content_length is not None
                and response.content_length > MAX_TELEGRAM_DOCUMENT_BYTES
            ):
                raise APIRequestError(
                    "EXPORT_TOO_LARGE",
                    "Narrow the date range before exporting.",
                )
            async for chunk in response.content.iter_chunked(64 * 1024):
                if len(content) + len(chunk) > MAX_TELEGRAM_DOCUMENT_BYTES:
                    raise APIRequestError(
                        "EXPORT_TOO_LARGE",
                        "Narrow the date range before exporting.",
                    )
                content.extend(chunk)
    except TimeoutError as exc:
        logger.error("Timeout downloading export from %s", endpoint)
        raise APIRequestError("TIMEOUT") from exc
    except aiohttp.ClientConnectorError as exc:
        logger.error("Connection error downloading export from %s: %s", endpoint, str(exc))
        raise APIRequestError("CONNECTION_ERROR", str(exc)) from exc
    except aiohttp.ClientError as exc:
        logger.error("Client error downloading export from %s: %s", endpoint, str(exc))
        raise APIRequestError("CLIENT_ERROR", str(exc)) from exc

    if not content:
        raise APIRequestError("API_ERROR", "Backend returned an empty export")
    return bytes(content)


def absolute_media_url(photo_url: str) -> str:
    """Resolve backend-relative media URLs for Telegram's remote-photo fetch."""
    if photo_url.startswith(("http://", "https://")):
        return photo_url
    if not API_URL:
        raise ValueError("API_URL is required to resolve relative photo URLs")
    return urljoin(f"{API_URL.rstrip('/')}/", photo_url)


async def get_client_profile(
    user_id: int,
    first_name: str,
    tg_username: str | None = None,
) -> dict:
    """Получить или создать профиль клиента"""
    params = {"tg_id": user_id, "client_name": first_name}
    if tg_username:
        params["tg_username"] = tg_username
    return await api_request(
        "POST",
        "/api/v1/clients/get-or-create/",
        params=params,
    )
