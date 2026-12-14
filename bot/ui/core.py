"""Ядро дизайн-системы Telegram-интерфейса.

Всё визуальное (тексты, цвета кнопок, форматирование дат и цен, карточки,
индикатор прогресса) живёт в пакете ``bot.ui``. Хендлеры занимаются только
логикой: ходят в API, меняют состояние и просят ``bot.ui`` нарисовать экран.

Принципы:
  * никаких декоративных эмодзи — иерархию задают жирный шрифт и цвет кнопок
    (primary / success / danger);
  * одно главное действие на экран, оно выделено цветом;
  * из любого экрана есть выход (назад / отмена / в меню);
  * весь пользовательский ввод экранируется.

Цвета кнопок (Bot API 9.4+) можно отключить переменной окружения
``UI_BUTTON_STYLES=0`` — тогда кнопки будут стандартными.
"""

from __future__ import annotations

import html
import os
import re
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

# ──────────────────────────── Тема ────────────────────────────

BUTTON_STYLES = os.getenv("UI_BUTTON_STYLES", "1").strip().lower() not in {"0", "false", "no", "off"}

NBSP = "\u00a0"
BAR_ON, BAR_OFF = "▰", "▱"

# Единственные «эмодзи» интерфейса — цветные точки статуса записи.
# Они несут смысл (статус), а не украшают. При желании заменяются здесь.
STATUS_DOT = {
    "scheduled": "🔵",
    "completed": "🟢",
    "no_show": "🟠",
    "cancelled": "🔴",
}
STATUS_TEXT = {
    "scheduled": "Запланирована",
    "completed": "Выполнена",
    "no_show": "Клиент не пришёл",
    "cancelled": "Отменена",
}

NOOP = "ui_noop"  # callback для «неактивных» кнопок (заголовки, разделители)

LABEL_BACK = "‹ Назад"
LABEL_CANCEL = "Отмена"
LABEL_MENU = "В меню"

MONTHS_NOM = [
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
]
MONTHS_GEN = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
]
WEEKDAYS_SHORT = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
WEEKDAYS_FULL = [
    "понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье",
]


# ──────────────────────── Форматирование ──────────────────────

def esc(value: Any) -> str:
    """Экранирование пользовательских данных для HTML parse_mode."""
    return html.escape("" if value is None else str(value), quote=False)


def b(value: Any) -> str:
    return f"<b>{esc(value)}</b>"


def i(value: Any) -> str:
    return f"<i>{esc(value)}</i>"


def mono(value: Any) -> str:
    """Моноширинный текст: в Telegram по тапу копируется (удобно для телефона)."""
    return f"<code>{esc(value)}</code>"


def tg_username_link(value: Any) -> str:
    username = str(value or "").strip().removeprefix("@")
    if not username:
        return "не указан"
    if re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
        return f'<a href="https://t.me/{username}">@{username}</a>'
    return f"@{esc(username)}"


def detail_lines(*lines: str | None) -> str:
    """Собирает строки сведений без оформления Telegram как цитаты."""
    return "\n".join(line for line in lines if line)


def business_bio_sections(bio: dict | str | None) -> list[str]:
    if isinstance(bio, str):
        bio = {"description": bio}
    if not isinstance(bio, dict):
        bio = {}

    fields = (
        ("description", "Описание"),
        ("address", "Адрес"),
        ("contacts", "Контакты"),
    )
    return [
        f"<b>{label}</b>\n{esc(value.strip())}"
        for key, label in fields
        if isinstance((value := bio.get(key)), str) and value.strip()
    ]


def _to_number(value: Any):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else f


def money(value: Any) -> str:
    """1200 -> «1 200 ₽» (с неразрывными пробелами)."""
    n = _to_number(value)
    if n is None:
        return f"{value}{NBSP}₽"
    if isinstance(n, int):
        s = f"{n:,}".replace(",", NBSP)
    else:
        s = f"{n:,.2f}".replace(",", NBSP).replace(".", ",")
    return f"{s}{NBSP}₽"


def mins(value: Any) -> str:
    """90 -> «1 ч 30 мин», 45 -> «45 мин»."""
    n = _to_number(value)
    if n is None:
        return str(value)
    h, r = divmod(int(n), 60)
    if h and r:
        return f"{h}{NBSP}ч {r}{NBSP}мин"
    if h:
        return f"{h}{NBSP}ч"
    return f"{r}{NBSP}мин"


def plural(n: int, forms: tuple[str, str, str]) -> str:
    """plural(2, ('запись', 'записи', 'записей')) -> 'записи'."""
    n = abs(int(n)) % 100
    if 11 <= n <= 19:
        return forms[2]
    n %= 10
    if n == 1:
        return forms[0]
    if 2 <= n <= 4:
        return forms[1]
    return forms[2]


def bar(step: int, total: int) -> str:
    step = max(0, min(step, total))
    return BAR_ON * step + BAR_OFF * (total - step)


def day_label(d: date, today: date | None = None) -> str:
    """«Сегодня» / «Завтра» / «вт, 12 ноября»."""
    if today is not None:
        delta = (d - today).days
        if delta == 0:
            return "Сегодня"
        if delta == 1:
            return "Завтра"
    return f"{WEEKDAYS_SHORT[d.weekday()]}, {d.day} {MONTHS_GEN[d.month - 1]}"


def date_long(d: date, today: date | None = None) -> str:
    """«вторник, 12 ноября» (+ год, если он не текущий)."""
    text = f"{WEEKDAYS_FULL[d.weekday()]}, {d.day} {MONTHS_GEN[d.month - 1]}"
    if today is not None and d.year != today.year:
        text += f" {d.year}"
    return text


def date_short(d: date) -> str:
    return f"{d.day:02d}.{d.month:02d}"


def clock(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def when(start: datetime, end: datetime | None = None, today: date | None = None) -> str:
    """«Завтра, 15:00–16:00»."""
    span = clock(start) if end is None else f"{clock(start)}–{clock(end)}"
    return f"{day_label(start.date(), today)}, {span}"


def local_now() -> datetime:
    """Текущее локальное время бизнеса (с учётом смещения из Gateway)."""
    from bot.utils.time_utils import now_utc, utc_to_local  # ленивый импорт

    return utc_to_local(now_utc())


# ───────────────────────── Компоненты ─────────────────────────

def block(*parts: str | None) -> str:
    """Склеить части сообщения через пустую строку, пропуская пустые."""
    return "\n\n".join(p for p in parts if p)


def title(text: str, subtitle: str | None = None) -> str:
    return f"{b(text)}\n{i(subtitle)}" if subtitle else b(text)


def flow_header(name: str, step: int, total: int) -> str:
    """«Новая запись» + индикатор прогресса."""
    return f"{b(name)}\n{bar(step, total)}  Шаг {step} из {total}"


_NOTICE_MARK = {"success": "✓ ", "error": "✕ ", "warning": "▲ ", "info": ""}


def notice(kind: str, heading: str, body: str | None = None) -> str:
    """Короткое сообщение о результате. body — уже безопасный html."""
    head = b(f"{_NOTICE_MARK.get(kind, '')}{heading}")
    return f"{head}\n\n{body}" if body else head


def error_line(error: str | None) -> str | None:
    """Строка валидации под полем ввода."""
    return f"{b('▲ ' + error)}" if error else None


@dataclass
class Screen:
    """Готовый экран: текст (HTML), клавиатура и необязательная фотография."""

    text: str
    markup: InlineKeyboardMarkup | None = None
    photo_url: str | None = None
    reply_keyboard: ReplyKeyboardMarkup | ReplyKeyboardRemove | None = None

    def __iter__(self):  # позволяет: text, markup = screen
        yield self.text
        yield self.markup


@dataclass
class Appt:
    """Единое представление записи для всех экранов (время — локальное)."""

    id: Any
    start: datetime
    end: datetime | None
    service: str
    price: Any
    staff: str
    client: str
    phone: str | None
    status: str
    client_id: Any = None
    service_id: int | None = None
    staff_id: int | None = None
    source_start_time: str | None = None
    tg_username: str | None = None


def parse_appt(apt: dict, to_local: Callable[[datetime], datetime]) -> Appt:
    start = to_local(datetime.fromisoformat(apt["start_time"]))
    end_raw = apt.get("end_time")
    end = to_local(datetime.fromisoformat(end_raw)) if end_raw else None
    service = apt.get("service") or {}
    staff = apt.get("staff") or {}
    client = apt.get("client") or {}
    return Appt(
        id=apt.get("id"),
        start=start,
        end=end,
        service=service.get("name", ""),
        price=service.get("price"),
        staff=staff.get("name", ""),
        client=apt.get("client_name", ""),
        phone=apt.get("client_phone"),
        status=apt.get("status", "scheduled"),
        client_id=apt.get("client_id"),
        service_id=apt.get("service_id"),
        staff_id=apt.get("staff_id"),
        source_start_time=apt.get("start_time"),
        tg_username=(
            apt.get("client_tg_username")
            or client.get("tg_username")
            or apt.get("tg_username")
        ),
    )


# ─────────────────────────── Кнопки ───────────────────────────

def btn(text: str, data: str | None = None, *, url: str | None = None, style: str | None = None) -> InlineKeyboardButton:
    kwargs: dict[str, Any] = {"text": text}
    if url is not None:
        kwargs["url"] = url
    else:
        kwargs["callback_data"] = data
    if style and BUTTON_STYLES:
        kwargs["style"] = style
    return InlineKeyboardButton(**kwargs)


def primary(text: str, data: str | None = None, **kw) -> InlineKeyboardButton:
    return btn(text, data, style="primary", **kw)


def success(text: str, data: str | None = None, **kw) -> InlineKeyboardButton:
    return btn(text, data, style="success", **kw)


def danger(text: str, data: str | None = None, **kw) -> InlineKeyboardButton:
    return btn(text, data, style="danger", **kw)


def noop(text: str) -> InlineKeyboardButton:
    return btn(text, NOOP)


def keyboard(*rows: Sequence[InlineKeyboardButton] | None) -> InlineKeyboardMarkup:
    """Собрать клавиатуру, выбросив пустые ряды."""
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows if r])


def phone_share_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Поделиться номером", request_contact=True)],
            [KeyboardButton(text="Отмена")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder="Введите номер или поделитесь контактом",
    )


def chunk(buttons: Iterable[InlineKeyboardButton], size: int) -> list[list[InlineKeyboardButton]]:
    """Разбить кнопки на ряды по ``size``."""
    out: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for button in buttons:
        row.append(button)
        if len(row) == size:
            out.append(row)
            row = []
    if row:
        out.append(row)
    return out


def nav(back: str | None = None, cancel: str | None = None, home: str | None = None,
        *, back_label: str = LABEL_BACK, cancel_label: str = LABEL_CANCEL, home_label: str = LABEL_MENU):
    """Нижний ряд навигации: [‹ Назад] [Отмена] / [В меню]."""
    row = []
    if back:
        row.append(btn(back_label, back))
    if cancel:
        row.append(btn(cancel_label, cancel))
    if home:
        row.append(btn(home_label, home))
    return row


def pager(page: int, total_pages: int, data_for: Callable[[int], str]) -> list[InlineKeyboardButton]:
    """Ряд пагинации: [‹] [2 / 5] [›]. Пустой, если страница одна."""
    if total_pages <= 1:
        return []
    prev_btn = btn("‹", data_for(page - 1)) if page > 0 else noop("·")
    next_btn = btn("›", data_for(page + 1)) if page < total_pages - 1 else noop("·")
    return [prev_btn, noop(f"{page + 1} / {total_pages}"), next_btn]


# ─────────────────────── Типовые экраны ───────────────────────

def is_rate_limit(exc: BaseException) -> bool:
    return getattr(exc, "code", None) == "RATE_LIMIT" or "RATE_LIMIT" in str(exc)


def rate_limit_screen(markup: InlineKeyboardMarkup | None = None) -> Screen:
    return Screen(
        notice("warning", "Слишком много запросов", "Подождите несколько секунд и попробуйте снова."),
        markup,
    )


def failure_screen(what: str, markup: InlineKeyboardMarkup | None = None) -> Screen:
    """Человеческая обёртка для технических ошибок: «Не получилось …»."""
    return Screen(
        notice("error", what, "Что-то пошло не так. Попробуйте ещё раз через минуту."),
        markup,
    )


def api_error_screen(exc: BaseException, what: str, markup: InlineKeyboardMarkup | None = None) -> Screen:
    if type(exc).__name__ == "SubscriptionInactiveError":  # без импорта bot.utils (циклы)
        return Screen(notice("info", "Сервис временно недоступен", "Попробуйте обратиться чуть позже."), markup)
    return rate_limit_screen(markup) if is_rate_limit(exc) else failure_screen(what, markup)


def unavailable_screen() -> Screen:
    return Screen(notice("info", "Сервис временно недоступен", "Загляните чуть позже."))


# ───────────────────────── Доставка ───────────────────────────

async def _answer_screen(message, scr: Screen):
    reply_markup = scr.reply_keyboard if scr.reply_keyboard is not None else scr.markup
    if scr.photo_url:
        photo = await _photo_input(scr.photo_url)
        return await message.answer_photo(
            photo=photo,
            caption=scr.text,
            reply_markup=reply_markup,
            parse_mode="HTML",
        )
    return await message.answer(scr.text, reply_markup=reply_markup, parse_mode="HTML")


async def _photo_input(photo_url: str) -> BufferedInputFile:
    from bot.utils.api import api_download_media
    content, filename = await api_download_media(photo_url)
    return BufferedInputFile(content, filename=filename)


async def _remove_message(message) -> None:
    with suppress(TelegramBadRequest):
        await message.delete()


async def show(message, scr: Screen) -> None:
    """Replace a text/photo message while preserving its inline keyboard."""
    if scr.reply_keyboard is not None:
        await _answer_screen(message, scr)
        await _remove_message(message)
        return

    if scr.photo_url and getattr(message, "photo", None):
        try:
            await message.edit_media(
                media=InputMediaPhoto(
                    media=await _photo_input(scr.photo_url),
                    caption=scr.text,
                    parse_mode="HTML",
                ),
                reply_markup=scr.markup,
            )
            return
        except TelegramBadRequest as exc:
            if "not modified" in str(exc).lower():
                return

    if scr.photo_url or getattr(message, "photo", None):
        await _answer_screen(message, scr)
        await _remove_message(message)
        return

    try:
        await message.edit_text(scr.text, reply_markup=scr.markup, parse_mode="HTML")
    except TelegramBadRequest as e:
        if "not modified" in str(e).lower():
            return
        await _answer_screen(message, scr)


async def send(message, scr: Screen):
    """Отправить экран новым сообщением."""
    return await _answer_screen(message, scr)


async def flow_reply(message, state, scr: Screen) -> None:
    """Ответ на текстовый ввод пользователя в «одноэкранном» режиме.

    Вместо новой «простыни» сообщений обновляем то же сообщение-экран
    (его id лежит в FSM-данных под ``ui_msg_id``), а введённое пользователем
    сообщение удаляем. Если что-то не получилось — спокойно шлём новое.
    """
    data = await state.get_data()
    msg_id = data.get("ui_msg_id")

    with suppress(Exception):
        await message.delete()

    if isinstance(scr.reply_keyboard, ReplyKeyboardRemove) and scr.markup is not None:
        removal = await message.answer(".", reply_markup=scr.reply_keyboard)
        with suppress(TelegramBadRequest):
            await message.bot.delete_message(message.chat.id, removal.message_id)
        scr.reply_keyboard = None

    if scr.reply_keyboard is not None:
        sent = await _answer_screen(message, scr)
        if msg_id:
            with suppress(TelegramBadRequest):
                await message.bot.delete_message(message.chat.id, msg_id)
        await state.update_data(
            ui_msg_id=sent.message_id,
            ui_msg_is_photo=bool(scr.photo_url),
        )
        return

    if msg_id:
        if scr.photo_url:
            if data.get("ui_msg_is_photo"):
                try:
                    await message.bot.edit_message_media(
                        chat_id=message.chat.id,
                        message_id=msg_id,
                        media=InputMediaPhoto(
                            media=await _photo_input(scr.photo_url),
                            caption=scr.text,
                            parse_mode="HTML",
                        ),
                        reply_markup=scr.markup,
                    )
                    return
                except TelegramBadRequest as exc:
                    if "not modified" in str(exc).lower():
                        return
            else:
                sent = await _answer_screen(message, scr)
                with suppress(TelegramBadRequest):
                    await message.bot.delete_message(message.chat.id, msg_id)
                await state.update_data(ui_msg_id=sent.message_id, ui_msg_is_photo=True)
                return
        elif not data.get("ui_msg_is_photo"):
            try:
                await message.bot.edit_message_text(
                    chat_id=message.chat.id,
                    message_id=msg_id,
                    text=scr.text,
                    reply_markup=scr.markup,
                    parse_mode="HTML",
                )
                return
            except TelegramBadRequest as exc:
                if "not modified" in str(exc).lower():
                    return
        else:
            sent = await _answer_screen(message, scr)
            with suppress(TelegramBadRequest):
                await message.bot.delete_message(message.chat.id, msg_id)
            await state.update_data(ui_msg_id=sent.message_id, ui_msg_is_photo=False)
            return

    sent = await _answer_screen(message, scr)
    if msg_id:
        with suppress(TelegramBadRequest):
            await message.bot.delete_message(message.chat.id, msg_id)
    await state.update_data(ui_msg_id=sent.message_id, ui_msg_is_photo=bool(scr.photo_url))
