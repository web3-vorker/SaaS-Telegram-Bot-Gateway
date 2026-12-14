import json
from datetime import date, datetime, timedelta
from pathlib import Path

from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext

from bot.utils import api_request
from bot.utils.api import APIRequestError, SubscriptionInactiveError
from bot.utils.logger import logger
from bot.widgets.api import (
    MAX_WIDGET_STATE_BYTES,
    AnswerWidgetQuery,
    EditMessageWidgetData,
    SendWidget,
    validate_widget_html,
)

_WIDGET_HTML_PATH = Path(__file__).resolve().parents[1] / "widgets" / "admin_day.html"


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _short_time(value: datetime) -> str:
    return value.strftime("%H:%M")


def _page_state(
    day_data: dict,
    target_date: str,
    page_number: int,
    pages_count: int,
    staff_rows: list[dict],
    period_start: datetime,
    period_end: datetime,
    working_windows: list[dict],
    *,
    details: bool,
) -> dict:
    work = []
    for window in working_windows:
        start = max(_time(window["start"]), period_start)
        end = min(_time(window["end"]), period_end)
        if start < end:
            work.append([_short_time(start), _short_time(end)])

    rendered_staff = []
    for staff in staff_rows:
        appointments = []
        for item in staff["appointments"]:
            start = _time(item["start_time"])
            end = _time(item["end_time"])
            if start >= period_end or end <= period_start:
                continue
            start, end = max(start, period_start), min(end, period_end)
            compact = {
                "start": _short_time(start),
                "end": _short_time(end),
                "overlap": bool(item.get("overlaps_with")),
                "client_overlap": bool(item.get("client_overlaps_with")),
                "status": str(item.get("status") or "")[:12],
            }
            if details:
                compact["client"] = str(item.get("client_name") or "Клиент")[:14]
                compact["service"] = str(item.get("service_name") or "Услуга")[:14]
            appointments.append(compact)
        rendered_staff.append({
            "name": str(staff.get("name") or "Сотрудник")[:18],
            "appointments": appointments,
        })

    return {
        "view": "day",
        "date": target_date,
        "heading": "Обзор дня",
        "period": [_short_time(period_start), _short_time(period_end)],
        "work": work,
        "staff": rendered_staff,
        "page": page_number,
        "pages": pages_count,
    }


def _build_pages(day_data: dict) -> list[dict]:
    target_date = str(day_data.get("date") or "")
    date.fromisoformat(target_date)
    staffs = day_data.get("staff") or []
    working_windows = day_data.get("working_windows") or []
    appointment_times = [
        (_time(item["start_time"]), _time(item["end_time"]))
        for staff in staffs
        for item in staff.get("appointments", [])
        if item.get("start_time") and item.get("end_time")
    ]

    if working_windows:
        day_start = min(_time(item["start"]) for item in working_windows)
        day_end = max(_time(item["end"]) for item in working_windows)
    elif appointment_times:
        day_start = min(start for start, _ in appointment_times)
        day_end = max(end for _, end in appointment_times)
    else:
        return [{
            "view": "day",
            "date": target_date,
            "heading": "Обзор дня",
            "message": "На этот день нет рабочих часов и записей.",
            "period": ["00:00", "00:00"],
            "work": [],
            "staff": [],
            "page": 0,
            "pages": 1,
        }]

    for interval_minutes in (120, 60, 30, 15):
        periods = []
        cursor = day_start
        while cursor < day_end:
            end = min(cursor + timedelta(minutes=interval_minutes), day_end)
            periods.append((cursor, end))
            cursor = end

        for staff_page_size in (4, 2, 1):
            page_pairs = [
                (staff_page, period)
                for period in periods
                for staff_page in (
                    [staffs[index:index + staff_page_size]
                     for index in range(0, len(staffs), staff_page_size)]
                    or [[]]
                )
            ]
            for details in (True, False):
                pages_count = len(page_pairs)
                pages = [
                    _page_state(
                        day_data,
                        target_date,
                        index,
                        pages_count,
                        staff_page,
                        period_start,
                        period_end,
                        working_windows,
                        details=details,
                    )
                    for index, (staff_page, (period_start, period_end)) in enumerate(page_pairs)
                ]
                if all(
                    len(json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                    <= MAX_WIDGET_STATE_BYTES
                    for page in pages
                ):
                    return pages

    raise ValueError("Day overview cannot be represented within Telegram Widget state limits")


async def _load_pages(target_date: str) -> list[dict]:
    date.fromisoformat(target_date)
    day_data = await api_request(
        "GET",
        "/admin/appointments/day/",
        params={"date": target_date},
    )
    if not isinstance(day_data, dict) or not isinstance(day_data.get("staff"), list):
        raise TypeError("Backend returned an invalid day schedule")
    return _build_pages(day_data)


async def start_admin_day_widget(message, state: FSMContext, target_date: date) -> None:
    if message.chat.type != "private":
        await message.answer("Откройте обзор дня в личном чате с ботом.")
        return

    pages = await _load_pages(target_date.isoformat())
    html = _WIDGET_HTML_PATH.read_text(encoding="utf-8")
    validate_widget_html(html)
    chat_id = message.chat.id
    sent = await message.bot(
        SendWidget(
            chat_id=chat_id,
            html=html,
            caption="Расписание сотрудников и записей на выбранный день.",
            chat_data=json.dumps(pages[0], ensure_ascii=False, separators=(",", ":")),
            allow_queries=True,
        )
    )
    logger.info(
        "admin_day_widget_sent",
        user_id=message.from_user.id,
        chat_id=chat_id,
        message_id=sent.message_id,
        date=target_date.isoformat(),
    )
    await state.clear()
    await state.update_data(
        admin_day_widget=True,
        admin_day_user_id=message.from_user.id,
        admin_day_chat_id=chat_id,
        admin_day_message_id=sent.message_id,
        admin_day_pages=pages,
        admin_day_date=target_date.isoformat(),
    )


async def handle_admin_day_widget_query(bot, query: dict, state: FSMContext) -> None:
    query_id = query.get("id")
    sender = query.get("from") or {}
    chat = query.get("chat") or {}
    action = query.get("data")
    saved = await state.get_data()
    if (
        not isinstance(query_id, str)
        or not isinstance(sender, dict)
        or not isinstance(chat, dict)
        or not saved.get("admin_day_widget")
        or sender.get("id") != saved.get("admin_day_user_id")
        or chat.get("id") != saved.get("admin_day_chat_id")
        or query.get("message_id") != saved.get("admin_day_message_id")
        or chat.get("type") != "private"
        or not isinstance(action, str)
        or len(action.encode("utf-8")) > 64
    ):
        if isinstance(query_id, str):
            await bot(AnswerWidgetQuery(
                widget_query_id=query_id,
                data='{"error":"Обзор дня устарел. Откройте его заново."}',
            ))
        return

    pages = saved.get("admin_day_pages") or []
    if action.startswith("p") and action[1:].isdigit():
        index = int(action[1:])
        if not 0 <= index < len(pages):
            await bot(AnswerWidgetQuery(
                widget_query_id=query_id,
                data='{"error":"Страница обзора больше недоступна."}',
            ))
            return
        is_date_change = False
    elif action in {"d-1", "d1"}:
        index = 0
        is_date_change = True
    else:
        await bot(AnswerWidgetQuery(
            widget_query_id=query_id,
            data='{"error":"Неизвестное действие."}',
        ))
        return

    await bot(AnswerWidgetQuery(widget_query_id=query_id, data='{"ok":true}'))
    try:
        if is_date_change:
            current = date.fromisoformat(saved["admin_day_date"])
            shift = -1 if action == "d-1" else 1
            pages = await _load_pages((current + timedelta(days=shift)).isoformat())
            await state.update_data(
                admin_day_pages=pages,
                admin_day_date=pages[0]["date"],
            )
        page = pages[index]
        await bot(EditMessageWidgetData(
            chat_id=saved["admin_day_chat_id"],
            message_id=saved["admin_day_message_id"],
            chat_data=json.dumps(page, ensure_ascii=False, separators=(",", ":")),
        ))
    except (
        APIRequestError,
        SubscriptionInactiveError,
        TelegramAPIError,
        TypeError,
        ValueError,
        KeyError,
    ) as exc:
        logger.error(
            "admin_day_widget_update_failed",
            user_id=sender.get("id"),
            action=action,
            error=str(exc),
        )
        error_state = {
            "view": "day",
            "date": saved.get("admin_day_date"),
            "heading": "Обзор дня",
            "message": "Не удалось загрузить расписание. Попробуйте ещё раз.",
            "period": ["00:00", "00:00"],
            "work": [],
            "staff": [],
            "page": 0,
            "pages": 1,
        }
        await bot(EditMessageWidgetData(
            chat_id=saved["admin_day_chat_id"],
            message_id=saved["admin_day_message_id"],
            chat_data=json.dumps(error_state, ensure_ascii=False, separators=(",", ":")),
        ))
