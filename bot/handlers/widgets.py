import math
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import ReplyKeyboardRemove

from bot.init_bot import dp
from bot.states import BookingStates
from bot.ui import client as client_ui
from bot.ui.core import (
    MONTHS_GEN,
    WEEKDAYS_SHORT,
    local_now,
    mins,
    money,
    phone_share_keyboard,
)
from bot.utils import api_request, utc_to_local
from bot.utils.api import (
    APIRequestError,
    SubscriptionInactiveError,
    api_media_widget_url,
)
from bot.utils.logger import logger
from bot.utils.phone import phone_from_message
from bot.widgets.api import (
    MAX_WIDGET_STATE_BYTES,
    AnswerWidgetQuery,
    EditMessageWidgetData,
    SendWidget,
    encode_widget_state,
    validate_widget_html,
)

_WIDGET_HTML_PATH = Path(__file__).resolve().parents[1] / "widgets" / "booking.html"
_PAGE_SIZE = 5
_SERVICE_CARD_STAFF_PAGE_SIZE = 2
_DAY_PAGE_SIZE = 10
_SLOT_PAGE_SIZE = 10
_PHONE_PATTERN = re.compile(r"^[+\d][\d ()-]{8,}$")


def _widget_state(flow: dict) -> str:
    view = flow.get("view", "services")
    page = max(0, flow.get("page", 0))
    state: dict = {"view": view}

    if view == "services":
        services = flow.get("services", [])
        pages = max(1, math.ceil(len(services) / _PAGE_SIZE))
        page = min(page, pages - 1)
        selected = services[page * _PAGE_SIZE:(page + 1) * _PAGE_SIZE]
        state.update(
            heading="Выберите услугу",
            items=[
                {
                    "id": item["id"],
                    "name": str(item.get("name") or "Услуга")[:36],
                    "price": money(item.get("price")),
                    "duration": mins(item.get("duration_minutes")),
                }
                for item in selected
            ],
            page=page,
            pages=pages,
        )
    elif view == "service":
        service = flow.get("service") or {}
        staffs = flow.get("staffs", [])
        page_size = (
            _SERVICE_CARD_STAFF_PAGE_SIZE
            if flow.get("service_image_available", flow.get("service_image"))
            else _PAGE_SIZE
        )
        pages = max(1, math.ceil(len(staffs) / page_size))
        page = min(page, pages - 1)
        selected = staffs[page * page_size:(page + 1) * page_size]
        state.update(
            heading="Информация об услуге",
            service={
                "id": service.get("id"),
                "name": str(service.get("name") or "Услуга")[:40],
                "price": money(service.get("price")),
                "duration": mins(service.get("duration_minutes")),
                "description": str(service.get("description") or "")[
                    :40
                    if flow.get("service_image_available", flow.get("service_image"))
                    else 130
                ],
                "image": flow.get("service_image"),
            },
            staff_count=len(staffs),
            items=[
                {
                    "id": item["id"],
                    "name": str(item.get("name") or "Мастер")[:32],
                    "role": str(item.get("role") or "")[:20],
                }
                for item in selected
            ],
            page=page,
            pages=pages,
        )
    elif view == "staffs":
        staffs = flow.get("staffs", [])
        pages = max(1, math.ceil(len(staffs) / _PAGE_SIZE))
        page = min(page, pages - 1)
        selected = staffs[page * _PAGE_SIZE:(page + 1) * _PAGE_SIZE]
        service = flow.get("service") or {}
        state.update(
            heading="Выберите мастера",
            subtitle=str(service.get("name") or "")[:40],
            items=[
                {
                    "id": item["id"],
                    "name": str(item.get("name") or "Мастер")[:32],
                    "role": str(item.get("role") or "")[:20],
                }
                for item in selected
            ],
            page=page,
            pages=pages,
        )
    elif view == "staff":
        service = flow.get("service") or {}
        staff = flow.get("staff") or {}
        state.update(
            heading="Информация о мастере",
            service_name=str(service.get("name") or "")[:40],
            staff={
                "id": staff.get("id"),
                "name": str(staff.get("name") or "Мастер")[:40],
                "role": str(staff.get("role") or "")[:32],
                "bio": str(staff.get("bio") or "")[
                    :60
                    if flow.get("staff_image_available", flow.get("staff_image"))
                    else 180
                ],
                "image": flow.get("staff_image"),
            },
            back=flow.get("staff_back_action", "l"),
        )
    elif view == "days":
        days = flow.get("days", [])
        pages = max(1, math.ceil(len(days) / _DAY_PAGE_SIZE))
        page = min(page, pages - 1)
        selected = days[page * _DAY_PAGE_SIZE:(page + 1) * _DAY_PAGE_SIZE]
        state.update(
            heading="Выберите дату",
            subtitle=f"{flow.get('service', {}).get('name', '')} · {flow.get('staff', {}).get('name', '')}",
            items=[{"date": item, "label": _day_label(item)} for item in selected],
            page=page,
            pages=pages,
            back="X",
        )
    elif view == "slots":
        slots = flow.get("slots", [])
        pages = max(1, math.ceil(len(slots) / _SLOT_PAGE_SIZE))
        page = min(page, pages - 1)
        selected = slots[page * _SLOT_PAGE_SIZE:(page + 1) * _SLOT_PAGE_SIZE]
        state.update(
            heading="Выберите свободное время",
            subtitle=_day_label(flow.get("selected_date", "")),
            items=[item["label"] for item in selected],
            page=page,
            pages=pages,
            back="D",
        )
        flow["page_start"] = page * _SLOT_PAGE_SIZE
    elif view == "contact":
        selected = flow.get("selected_slot") or {}
        state.update(
            heading="Подтверждение записи",
            service_name=str(flow.get("service", {}).get("name") or "")[:40],
            staff_name=str(flow.get("staff", {}).get("name") or "")[:40],
            slot_label=selected.get("label", ""),
        )
    elif view == "done":
        booking = flow.get("booking") or {}
        state.update(
            heading="Запись подтверждена",
            service_name=str(booking.get("service") or "")[:40],
            staff_name=str(booking.get("staff") or "")[:40],
            slot_label=str(booking.get("slot") or "")[:100],
        )
    elif view == "error":
        state.update(
            heading="Не удалось продолжить",
            message=str(flow.get("error") or "Попробуйте ещё раз.")[:180],
            back=flow.get("error_back", "v"),
        )

    try:
        return encode_widget_state(state)
    except ValueError:
        if view == "staff":
            state["staff"]["bio"] = state["staff"]["bio"][:80]
            state["staff"].pop("image", None)
            flow.pop("staff_image", None)
        elif view == "service":
            state["service"]["description"] = state["service"]["description"][:60]
            state["items"] = state["items"][:2]
            state["service"].pop("image", None)
            flow.pop("service_image", None)
        elif view in {"services", "staffs"}:
            state["items"] = state["items"][:3]
        elif view in {"days", "slots"}:
            state["items"] = state["items"][:5]
        return encode_widget_state(state)


def _day_label(value: str) -> str:
    selected = date.fromisoformat(value)
    today = local_now().date()
    if selected == today:
        return f"Сегодня, {selected.day} {MONTHS_GEN[selected.month - 1]}"
    if (selected - today).days == 1:
        return f"Завтра, {selected.day} {MONTHS_GEN[selected.month - 1]}"
    return (
        f"{WEEKDAYS_SHORT[selected.weekday()]}, "
        f"{selected.day} {MONTHS_GEN[selected.month - 1]}"
    )


def _page_for(flow: dict, action: str) -> bool:
    if not action.startswith("p"):
        return False
    try:
        page = int(action[1:])
    except ValueError:
        return False
    if page < 0:
        return False
    view = flow.get("view")
    source = {
        "services": (flow.get("services", []), _PAGE_SIZE),
        "service": (
            flow.get("staffs", []),
            _SERVICE_CARD_STAFF_PAGE_SIZE
            if flow.get("service_image")
            else _PAGE_SIZE,
        ),
        "staffs": (flow.get("staffs", []), _PAGE_SIZE),
        "days": (flow.get("days", []), _DAY_PAGE_SIZE),
        "slots": (flow.get("slots", []), _SLOT_PAGE_SIZE),
    }.get(view)
    if source is None or page >= max(1, math.ceil(len(source[0]) / source[1])):
        return False
    flow["page"] = page
    return True


def _get_fsm(bot_id: int, chat_id: int, user_id: int) -> FSMContext:
    return FSMContext(
        storage=dp.storage,
        key=StorageKey(bot_id=bot_id, chat_id=chat_id, user_id=user_id),
    )


async def _publish_widget_state(bot, flow: dict) -> None:
    render_flow = dict(flow)
    if flow.get("view") == "service":
        render_flow.pop("service_image", None)
        try:
            render_flow["service_image"] = await api_media_widget_url(flow.get("service") or {})
        except APIRequestError as exc:
            logger.warning(
                "booking_widget_photo_unavailable",
                chat_id=flow["chat_id"],
                error=exc.code,
            )
        render_flow["service_image_available"] = bool(
            (flow.get("service") or {}).get("photo_url")
            or (flow.get("service") or {}).get("photo_media_id")
            or (flow.get("service") or {}).get("media_id")
        )
    elif flow.get("view") == "staff":
        render_flow.pop("staff_image", None)
        try:
            render_flow["staff_image"] = await api_media_widget_url(flow.get("staff") or {})
        except APIRequestError as exc:
            logger.warning(
                "booking_widget_photo_unavailable",
                chat_id=flow["chat_id"],
                error=exc.code,
            )
        render_flow["staff_image_available"] = bool(
            (flow.get("staff") or {}).get("photo_url")
            or (flow.get("staff") or {}).get("photo_media_id")
            or (flow.get("staff") or {}).get("media_id")
        )
    chat_data = _widget_state(render_flow)
    if len(chat_data.encode("utf-8")) > MAX_WIDGET_STATE_BYTES:
        raise ValueError("Widget state could not be reduced below Telegram's size limit")
    await bot(
        EditMessageWidgetData(
            chat_id=flow["chat_id"],
            message_id=flow["message_id"],
            chat_data=chat_data,
        )
    )


async def start_booking_widget(message, state: FSMContext, user_id: int) -> None:
    if message.chat.type != "private":
        await message.answer("Для записи откройте личный чат с ботом.")
        return
    services = await api_request("GET", "/api/v1/services/")
    if not isinstance(services, list):
        raise APIRequestError("API_ERROR", "Service list response is not a list")
    services = [
        item for item in services
        if isinstance(item, dict) and isinstance(item.get("id"), int)
    ]
    if not services:
        screen = client_ui.no_services()
        await message.answer(
            screen.text,
            reply_markup=screen.markup,
            parse_mode="HTML",
        )
        return

    html = _WIDGET_HTML_PATH.read_text(encoding="utf-8")
    validate_widget_html(html)
    chat_id = message.chat.id
    sent = await message.bot(
        SendWidget(
            chat_id=chat_id,
            html=html,
            caption="Выберите услугу, мастера и свободное время для записи.",
            chat_data=_widget_state({"view": "services", "services": services}),
            allow_queries=True,
        )
    )

    await state.clear()
    await state.update_data(
        widget_booking=True,
        widget_user_id=user_id,
        widget_chat_id=chat_id,
        widget_message_id=sent.message_id,
        widget_flow={
            "view": "services",
            "page": 0,
            "services": services,
            "chat_id": chat_id,
            "message_id": sent.message_id,
        },
    )
    await state.set_state(BookingStates.choosing_service)


async def _fresh_service(service_id: int) -> dict | None:
    services = await api_request("GET", "/api/v1/services/")
    if not isinstance(services, list):
        raise APIRequestError("API_ERROR", "Service list response is not a list")
    return next(
        (item for item in services if isinstance(item, dict) and item.get("id") == service_id),
        None,
    )


async def _get_staffs(service_id: int) -> list[dict]:
    staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")
    if not isinstance(staffs, list):
        raise APIRequestError("API_ERROR", "Staff list response is not a list")
    return [
        item for item in staffs
        if isinstance(item, dict) and isinstance(item.get("id"), int)
    ]


async def _get_flow(state: FSMContext, query: dict, user_id: int, chat_id: int) -> dict:
    saved = await state.get_data()
    flow = saved.get("widget_flow")
    if (
        not saved.get("widget_booking")
        or saved.get("widget_user_id") != user_id
        or saved.get("widget_chat_id") != chat_id
        or saved.get("widget_message_id") != query.get("message_id")
        or not isinstance(flow, dict)
        or flow.get("message_id") != query.get("message_id")
    ):
        raise ValueError("Widget session is no longer active")
    return flow


async def _process_action(bot, state: FSMContext, flow: dict, action: str) -> None:
    if flow.get("view") == "error":
        if action != flow.get("error_back"):
            raise ValueError("Invalid action for an error screen")
        flow.update(
            view=flow.get("error_return_view", "services"),
            page=0,
        )
        await _publish_widget_state(bot, flow)
        await state.update_data(widget_flow=flow)
        await state.set_state(BookingStates.choosing_service)
        return

    if _page_for(flow, action):
        await _publish_widget_state(bot, flow)
        await state.update_data(widget_flow=flow)
        return

    if action == "v":
        if flow.get("view") != "service":
            raise ValueError("Service card is not available")
        flow.update(view="services", page=0)
    elif action == "u":
        if flow.get("view") != "service":
            raise ValueError("Service is not selected")
        flow.update(view="staffs", page=0)
    elif action == "q":
        if flow.get("view") not in {"staffs", "staff"}:
            raise ValueError("Service card is not available")
        flow.update(view="service", page=0)
    elif action == "l":
        if flow.get("view") not in {"staff", "days"}:
            raise ValueError("Staff list is not available")
        flow.update(view="staffs", page=0)
    elif action == "x":
        if flow.get("view") != "staff":
            raise ValueError("Staff card is not available")
        flow.update(view=flow.get("staff_back_view", "staffs"), page=0)
    elif action == "X":
        if flow.get("view") != "days":
            raise ValueError("Staff card is not available")
        flow["view"] = "staff"
    elif action == "D":
        if flow.get("view") != "slots":
            raise ValueError("Date selection is not available")
        flow.update(view="days", page=0)
    elif action.startswith("s") and action[1:].isdigit():
        if flow.get("view") != "services":
            raise ValueError("Service list is not available")
        service_id = int(action[1:])
        if not any(item.get("id") == service_id for item in flow.get("services", [])):
            raise ValueError("Service is not available")
        service = await _fresh_service(service_id)
        if service is None:
            raise ValueError("Service is no longer available")
        staffs = await _get_staffs(service_id)
        flow.update(
            view="service",
            page=0,
            service=service,
            staffs=staffs,
            staff_back_view="service",
            service_image_available=bool(
                service.get("photo_url")
                or service.get("photo_media_id")
                or service.get("media_id")
            ),
        )
        await _publish_widget_state(bot, flow)
        await state.update_data(widget_flow=flow)
        return
    elif action.startswith("m") and action[1:].isdigit():
        staff_id = int(action[1:])
        staff = next(
            (item for item in flow.get("staffs", []) if item.get("id") == staff_id),
            None,
        )
        if staff is None or flow.get("view") not in {"service", "staffs"}:
            raise ValueError("Staff is not available for this service")
        fresh_staffs = await _get_staffs(flow["service"]["id"])
        staff = next((item for item in fresh_staffs if item.get("id") == staff_id), None)
        if staff is None:
            raise ValueError("Staff is no longer available for this service")
        flow.update(
            view="staff",
            staff=staff,
            staff_back_view=flow.get("view"),
            staff_back_action="x" if flow.get("view") == "service" else "l",
            staff_image_available=bool(
                staff.get("photo_url")
                or staff.get("photo_media_id")
                or staff.get("media_id")
            ),
        )
        await _publish_widget_state(bot, flow)
        await state.update_data(widget_flow=flow)
        return
    elif action == "c":
        if flow.get("view") != "staff":
            raise ValueError("Staff is not selected")
        staff_id = flow["staff"]["id"]
        service_id = flow["service"]["id"]
        staffs = await _get_staffs(service_id)
        staff = next((item for item in staffs if item.get("id") == staff_id), None)
        if staff is None:
            raise ValueError("Staff is no longer available for this service")
        free_days = await api_request(
            "GET",
            f"/api/v1/staffs/{staff_id}/free-days/",
            params={"service_id": service_id},
        )
        if isinstance(free_days, dict):
            free_days = free_days.get("days") or list(free_days.values())
        if not isinstance(free_days, list):
            raise APIRequestError("API_ERROR", "Free days response is not a list")
        days = sorted({
            str(item.get("date") if isinstance(item, dict) else item)
            for item in free_days
            if item
        })
        days = [item for item in days if _is_iso_date(item)]
        if not days:
            flow.update(
                view="error",
                error="У выбранного мастера пока нет свободных дат.",
                error_back=flow.get("staff_back_action", "l"),
                error_return_view=flow.get("staff_back_view", "staffs"),
            )
            await _publish_widget_state(bot, flow)
            await state.update_data(widget_flow=flow)
            return
        flow.update(view="days", page=0, staff=staff, days=days)
    elif action.startswith("d") and _is_iso_date(action[1:]):
        if flow.get("view") != "days":
            raise ValueError("Date is not available")
        selected_date = action[1:]
        if selected_date not in flow.get("days", []):
            raise ValueError("Date is not available")
        slots = await api_request(
            "GET",
            f"/api/v1/staffs/{flow['staff']['id']}/free-slots/",
            params={
                "date": selected_date,
                "service_id": flow["service"]["id"],
            },
        )
        if not isinstance(slots, list):
            raise APIRequestError("API_ERROR", "Free slots response is not a list")
        normalized = []
        for value in slots:
            slot = value.get("start_time") or value.get("time") or value.get("slot") if isinstance(value, dict) else value
            if not slot:
                continue
            try:
                start = datetime.fromisoformat(str(slot))
            except ValueError:
                continue
            normalized.append(
                {
                    "start": str(slot),
                    "label": utc_to_local(start).strftime("%H:%M"),
                }
            )
        if not normalized:
            flow.update(
                view="error",
                error="На эту дату свободного времени уже нет.",
                error_back="D",
                error_return_view="days",
                selected_date=selected_date,
            )
            await _publish_widget_state(bot, flow)
            await state.update_data(widget_flow=flow)
            return
        flow.update(view="slots", page=0, selected_date=selected_date, slots=normalized)
    elif action.startswith("t") and action[1:].isdigit():
        if flow.get("view") != "slots":
            raise ValueError("Time is not available")
        index = int(action[1:]) + flow.get("page_start", 0)
        slots = flow.get("slots", [])
        if index < 0 or index >= len(slots):
            raise ValueError("Time is no longer available")
        slot = slots[index]
        start = datetime.fromisoformat(slot["start"])
        duration = int(flow["service"].get("duration_minutes") or 0)
        if duration <= 0:
            raise ValueError("Invalid service duration")
        end = start + timedelta(minutes=duration)
        start_local = utc_to_local(start)
        end_local = utc_to_local(end)
        flow.update(
            view="contact",
            selected_slot={
                "start": start.isoformat(),
                "end": end.isoformat(),
                "label": (
                    f"{_day_label(flow['selected_date'])}, "
                    f"{start_local:%H:%M}–{end_local:%H:%M}"
                ),
            },
        )
        await _publish_widget_state(bot, flow)
        await state.update_data(
            widget_booking=True,
            widget_flow=flow,
            service_id=flow["service"]["id"],
            staff_id=flow["staff"]["id"],
            service_name=flow["service"].get("name"),
            service_price=flow["service"].get("price"),
            duration_minutes=duration,
            staff_name=flow["staff"].get("name"),
            start_time=flow["selected_slot"]["start"],
            end_time=flow["selected_slot"]["end"],
            date=flow["selected_date"],
            ui_msg_id=None,
        )
        await state.set_state(BookingStates.entering_name)
        prompt = await bot.send_message(
            chat_id=flow["chat_id"],
            text="Введите имя, на которое оформить запись.",
        )
        await state.update_data(widget_contact_prompt_id=prompt.message_id)
        return
    else:
        raise ValueError("Unknown Widget action")

    await _publish_widget_state(bot, flow)
    await state.update_data(widget_flow=flow)
    state_name = {
        "services": BookingStates.choosing_service,
        "service": BookingStates.choosing_service,
        "staffs": BookingStates.choosing_staff,
        "staff": BookingStates.choosing_staff,
        "days": BookingStates.choosing_date,
        "slots": BookingStates.choosing_time,
    }.get(flow["view"])
    if state_name is not None:
        await state.set_state(state_name)


def _is_iso_date(value: str) -> bool:
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


async def handle_widget_query(bot, query: dict) -> None:
    query_id = query.get("id")
    if not isinstance(query_id, str) or not query_id:
        raise ValueError("Widget query is missing its id")

    try:
        sender = query.get("from") or {}
        chat = query.get("chat") or {}
        query_type = query.get("type") or {}
        if not all(isinstance(item, dict) for item in (sender, chat, query_type)):
            raise ValueError("Invalid Widget query context")
        user_id = sender.get("id")
        chat_id = chat.get("id")
        message_id = query.get("message_id")
        action = query.get("data")
        if (
            not isinstance(user_id, int)
            or not isinstance(chat_id, int)
            or chat.get("type") != "private"
            or chat_id != user_id
            or not isinstance(message_id, int)
            or query_type.get("type") != "data"
            or not isinstance(action, str)
            or not 1 <= len(action.encode("utf-8")) <= 64
        ):
            raise ValueError("Invalid Widget query context")

        state = _get_fsm(bot.id, chat_id, user_id)
        if (await state.get_data()).get("admin_day_widget"):
            from bot.handlers.admin_widgets import handle_admin_day_widget_query

            await handle_admin_day_widget_query(bot, query, state)
            return
        flow = await _get_flow(state, query, user_id, chat_id)
    except (ValueError, APIRequestError, SubscriptionInactiveError) as exc:
        logger.info("booking_widget_query_rejected", query_id=query_id, error=str(exc))
        await bot(
            AnswerWidgetQuery(
                widget_query_id=query_id,
                data='{"error":"Запись устарела. Начните заново."}',
            )
        )
        return

    await bot(AnswerWidgetQuery(widget_query_id=query_id, data='{"ok":true}'))
    try:
        await _process_action(bot, state, flow, action)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        logger.warning(
            "booking_widget_backend_error",
            user_id=user_id,
            action=action,
            error=str(exc),
        )
        flow.update(
            view="error",
            error=(
                "Сервис временно недоступен. Попробуйте позже."
                if isinstance(exc, SubscriptionInactiveError)
                else "Не удалось загрузить данные. Попробуйте ещё раз."
            ),
            error_back="v",
            error_return_view="services",
        )
        await _publish_widget_state(bot, flow)
        await state.update_data(widget_flow=flow)
    except ValueError as exc:
        logger.info(
            "booking_widget_action_rejected",
            user_id=user_id,
            action=action,
            error=str(exc),
        )
        flow.update(
            view="error",
            error=str(exc),
            error_back="v",
            error_return_view="services",
        )
        await _publish_widget_state(bot, flow)
        await state.update_data(widget_flow=flow)


async def handle_widget_name_entry(message, state: FSMContext) -> bool:
    data = await state.get_data()
    if not data.get("widget_booking"):
        return False
    name = (message.text or "").strip()
    if not name:
        await message.answer("Введите имя текстом, пожалуйста.")
        return True
    await state.update_data(client_name=name)
    await state.set_state(BookingStates.entering_phone)
    prompt = await _send_phone_prompt(
        message,
        data.get("widget_contact_prompt_id"),
        "Поделитесь своим номером кнопкой ниже или введите его вручную для подтверждения записи.",
    )
    await state.update_data(widget_contact_prompt_id=prompt.message_id)
    return True


async def handle_widget_phone_entry(message, state: FSMContext) -> bool:
    data = await state.get_data()
    if not data.get("widget_booking"):
        return False
    if (message.text or "").strip() == "Отмена":
        await state.clear()
        await message.answer("Запись отменена.", reply_markup=ReplyKeyboardRemove())
        return True

    phone = phone_from_message(message)
    if not phone or not _PHONE_PATTERN.fullmatch(phone):
        await message.answer(
            "Поделитесь своим номером кнопкой или введите номер ещё раз.",
            reply_markup=phone_share_keyboard(),
        )
        return True

    flow = data.get("widget_flow")
    if not isinstance(flow, dict) or flow.get("view") != "contact":
        await message.answer(
            "Данные записи устарели. Начните запись заново.",
            reply_markup=ReplyKeyboardRemove(),
        )
        await state.clear()
        return True

    client_name = data.get("client_name")
    slot = flow.get("selected_slot") or {}
    try:
        client_response = await api_request(
            "POST",
            "/api/v1/clients/get-or-create/",
            params={
                "tg_id": message.from_user.id,
                "client_name": client_name,
                "phone": phone,
            },
        )
        client = client_response.get("client") if isinstance(client_response, dict) else None
        client_id = client.get("id") if isinstance(client, dict) else None
        if not client_id:
            raise APIRequestError("API_ERROR", "Client profile response is missing an id")

        result = await api_request(
            "POST",
            "/api/v1/appointments/create/",
            {
                "client_id": client_id,
                "client_name": client_name,
                "staff_id": flow["staff"]["id"],
                "service_id": flow["service"]["id"],
                "start_time": slot["start"],
                "end_time": slot["end"],
            },
        )
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("service"), dict)
            or not isinstance(result.get("staff"), dict)
            or not result.get("start_time")
            or not result.get("end_time")
        ):
            raise APIRequestError("API_ERROR", "Appointment response is incomplete")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        logger.warning(
            "booking_widget_appointment_failed",
            user_id=message.from_user.id,
            error=str(exc),
            status=getattr(exc, "status", None),
        )
        status = getattr(exc, "status", None)
        if status == 409:
            error = "Достигнут лимит активных записей. Проверьте раздел «Мои записи»."
        elif status == 400:
            error = "Выбранное время больше недоступно. Начните запись заново."
        else:
            error = "Не удалось создать запись. Попробуйте позже."
        flow.update(
            view="error",
            error=error,
            error_back="v",
        )
        await _publish_widget_state(message.bot, flow)
        await state.update_data(
            widget_flow=flow,
            widget_contact_prompt_id=None,
            client_name=None,
        )
        await state.set_state(BookingStates.choosing_service)
        await message.answer(flow["error"], reply_markup=ReplyKeyboardRemove())
        return True

    start = utc_to_local(datetime.fromisoformat(result["start_time"]))
    end = utc_to_local(datetime.fromisoformat(result["end_time"]))
    flow.update(
        view="done",
        booking={
            "service": result["service"]["name"],
            "staff": result["staff"]["name"],
            "slot": f"{_day_label(start.date().isoformat())}, {start:%H:%M}–{end:%H:%M}",
        },
    )
    await _publish_widget_state(message.bot, flow)
    await message.answer("Запись подтверждена в виджете.", reply_markup=ReplyKeyboardRemove())
    await state.clear()
    return True


async def _send_phone_prompt(message, prompt_id: int | None, text: str):
    prompt = await message.answer(text, reply_markup=phone_share_keyboard())
    if prompt_id is not None:
        try:
            await message.bot.delete_message(message.chat.id, prompt_id)
        except TelegramBadRequest as exc:
            logger.info(
                "booking_widget_prompt_delete_failed",
                chat_id=message.chat.id,
                message_id=prompt_id,
                error=str(exc),
            )
    return prompt
