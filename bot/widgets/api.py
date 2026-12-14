import json
import zlib

from aiogram.methods.base import TelegramMethod
from aiogram.types import Message

ALLOWED_UPDATES = [
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
    "business_connection",
    "business_message",
    "edited_business_message",
    "deleted_business_messages",
    "message_reaction",
    "message_reaction_count",
    "inline_query",
    "chosen_inline_result",
    "callback_query",
    "shipping_query",
    "pre_checkout_query",
    "purchased_paid_media",
    "poll",
    "poll_answer",
    "my_chat_member",
    "chat_member",
    "chat_join_request",
    "chat_boost",
    "removed_chat_boost",
    "managed_bot",
    "widget_query",
]

MAX_WIDGET_HTML_BYTES = 32_768
MAX_COMPRESSED_WIDGET_HTML_BYTES = 4_096
MAX_WIDGET_STATE_BYTES = 1_024


class SendWidget(TelegramMethod[Message]):
    chat_id: int
    html: str
    caption: str
    chat_data: str
    allow_queries: bool = True
    width: int | None = None
    height: int | None = None

    @property
    def __returning__(self) -> type[Message]:
        return Message

    @property
    def __api_method__(self) -> str:
        return "sendWidget"


class AnswerWidgetQuery(TelegramMethod[bool]):
    widget_query_id: str
    data: str | None = None

    @property
    def __returning__(self) -> type[bool]:
        return bool

    @property
    def __api_method__(self) -> str:
        return "answerWidgetQuery"


class EditMessageWidgetData(TelegramMethod[bool]):
    chat_id: int
    message_id: int
    chat_data: str

    @property
    def __returning__(self) -> type[bool]:
        return bool

    @property
    def __api_method__(self) -> str:
        return "editMessageWidgetData"


def encode_widget_state(state: dict) -> str:
    encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > MAX_WIDGET_STATE_BYTES:
        raise ValueError("Telegram Widget chat_data exceeds 1024 bytes")
    return encoded


def validate_widget_html(html: str) -> None:
    html_bytes = html.encode("utf-8")
    if not html_bytes or b"\0" in html_bytes:
        raise ValueError("Telegram Widget HTML must be non-empty and contain no NUL bytes")
    if len(html_bytes) > MAX_WIDGET_HTML_BYTES:
        raise ValueError("Telegram Widget HTML exceeds 32768 bytes")
    if len(zlib.compress(html_bytes, level=9)) > MAX_COMPRESSED_WIDGET_HTML_BYTES:
        raise ValueError("Compressed Telegram Widget HTML exceeds 4096 bytes")
