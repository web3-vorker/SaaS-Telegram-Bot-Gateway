# Клиентские хендлеры - команды для обычных пользователей
#
# Здесь только логика (API, состояния FSM). Вся визуальная часть — в bot.ui.

import asyncio
import calendar
from datetime import date, datetime, timedelta

from aiogram import F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram_uptodate.schemas import (
    DialogCalAct,
    DialogCalendarCallback,
)

from bot.config.config import bot_config
from bot.handlers.admin import send_admin_panel
from bot.handlers.widgets import (
    handle_widget_name_entry,
    handle_widget_phone_entry,
)
from bot.init_bot import dp
from bot.states import BookingStates
from bot.ui import client as ui
from bot.ui.core import (
    MONTHS_NOM,
    NOOP,
    WEEKDAYS_SHORT,
    Appt,
    Screen,
    api_error_screen,
    btn,
    failure_screen,
    flow_reply,
    keyboard,
    local_now,
    nav,
    noop,
    parse_appt,
    primary,
    send,
    show,
)
from bot.utils import api_request, get_client_profile, utc_to_local
from bot.utils.api import APIRequestError, SubscriptionInactiveError
from bot.utils.context import current_owner_tg_id
from bot.utils.phone import phone_from_message

# ───────────────────────── Хелперы ────────────────────────

def _today() -> date:
    return local_now().date()


def _menu_only() -> InlineKeyboardMarkup:
    return ui.menu_only_keyboard()


def _ctx(data: dict) -> dict:
    """Что уже выбрано пользователем — для карточки-резюме на экранах."""
    return {
        "service": data.get("service_name"),
        "price": data.get("service_price"),
        "duration": data.get("duration_minutes"),
        "staff": data.get("staff_name"),
    }


def _slot_ctx(data: dict) -> dict:
    """День и интервал выбранного слота (в локальном времени)."""
    start = utc_to_local(datetime.fromisoformat(data["start_time"]))
    end = utc_to_local(datetime.fromisoformat(data["end_time"]))
    return {
        "day": start.date(),
        "slot": f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}",
        "today": _today(),
    }


def _bounds(data: dict) -> tuple[tuple[int, int], tuple[int, int]]:
    """Допустимый диапазон месяцев календаря: (мин, макс) как (год, месяц)."""
    now = local_now()
    min_ym = (data.get("min_calendar_year") or now.year, data.get("min_calendar_month") or now.month)
    if data.get("max_calendar_year") and data.get("max_calendar_month"):
        max_ym = (data["max_calendar_year"], data["max_calendar_month"])
    else:
        max_ym = (now.year + 1, 1) if now.month == 12 else (now.year, now.month + 1)
    return min_ym, max_ym


async def _home_screen(user, *, with_upcoming: bool = True, profile: dict | None = None) -> Screen:
    """Главное меню. Ближайшая запись — приятный бонус: любые сбои молча пропускаем."""
    profile = profile or await get_client_profile(user.id, user.first_name, user.username)
    upcoming: Appt | None = None
    if with_upcoming:
        async def fetch() -> Appt | None:
            client_id = profile["client"]["id"]
            apts = await api_request("GET", f"/api/v1/clients/{client_id}/appointments/")
            now = local_now()
            future = [a for a in (parse_appt(x, utc_to_local) for x in (apts or [])) if a.start >= now]
            return min(future, key=lambda a: a.start) if future else None

        try:
            upcoming = await asyncio.wait_for(fetch(), timeout=4)
        except Exception:
            upcoming = None
    return ui.home(
        user.first_name,
        upcoming,
        _today(),
        business_name=profile.get("business_name"),
    )


class SimpleCalendarCallback(DialogCalendarCallback, prefix="simple_cal"):
    pass


class ClientDialogCalendar:
    ignore_callback = SimpleCalendarCallback(
        act=DialogCalAct.ignore, year=0, month=0, day=0
    ).pack()

    # Month navigation callbacks
    prev_month_callback = "prev_month"
    next_month_callback = "next_month"
    cancel_callback = "cancel"

    async def start_calendar(
        self,
        available_dates: list = None,
        display_year: int = None,
        display_month: int = None,
        today: date = None,
        can_prev: bool = True,
        can_next: bool = True,
    ) -> InlineKeyboardMarkup:
        """Календарь на один месяц: доступные дни выделены, занятые — точкой."""
        now = local_now()
        display_year = display_year or now.year
        display_month = display_month or now.month
        today = today or now.date()

        rows = [
            # Шапка: ‹  Ноябрь 2026  ›
            [
                btn("‹", self.prev_month_callback) if can_prev else noop("·"),
                btn(f"{MONTHS_NOM[display_month - 1]} {display_year}", self.ignore_callback),
                btn("›", self.next_month_callback) if can_next else noop("·"),
            ],
            # Дни недели
            [btn(day.capitalize(), self.ignore_callback) for day in WEEKDAYS_SHORT],
        ]

        for week in calendar.monthcalendar(display_year, display_month):
            row = []
            for day in week:
                if day == 0:
                    row.append(btn(" ", self.ignore_callback))
                    continue
                date_str = f"{display_year:04d}-{display_month:02d}-{day:02d}"
                if not available_dates or date_str in available_dates:
                    is_today = date(display_year, display_month, day) == today
                    row.append(primary(
                        f"[{day}]" if is_today else str(day),
                        SimpleCalendarCallback(
                            act=DialogCalAct.day, year=display_year, month=display_month, day=day
                        ).pack(),
                    ))
                else:
                    row.append(btn("·", self.ignore_callback))
            rows.append(row)

        rows.append(nav(cancel=self.cancel_callback, cancel_label="Отменить запись"))
        return keyboard(*rows)


calendar_picker = ClientDialogCalendar()


async def _calendar_screen(data: dict, year: int, month: int) -> Screen:
    min_ym, max_ym = _bounds(data)
    markup = await calendar_picker.start_calendar(
        available_dates=data.get("available_dates", []),
        display_year=year,
        display_month=month,
        today=_today(),
        can_prev=(year, month) > min_ym,
        can_next=(year, month) < max_ym,
    )
    return ui.calendar_screen(markup, **_ctx(data), today=_today())


async def _services_screen() -> tuple[Screen, bool]:
    services = await api_request("GET", "/api/v1/services/")
    if not services:
        return ui.no_services(), False
    return ui.services_list(services), True


async def _service_and_staffs(service_id: int) -> tuple[dict | None, list[dict]]:
    services = await api_request("GET", "/api/v1/services/")
    if not isinstance(services, list):
        raise APIRequestError("API_ERROR", "Service list response is not a list")
    service = next((item for item in services if item.get("id") == service_id), None)
    if service is None:
        return None, []
    if service.get("is_active") is False:
        return service, []
    staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")
    if not isinstance(staffs, list) or any(
        not isinstance(staff, dict)
        or type(staff.get("id")) is not int
        or staff["id"] <= 0
        for staff in staffs
    ):
        raise APIRequestError("API_ERROR", "Staff list response is not a list")
    staffs = [
        staff for staff in staffs
        if staff.get("is_active") is not False and staff.get("inactive_from") is None
    ]
    return service, staffs


async def _remember_service(state: FSMContext, service: dict, staffs: list[dict]) -> None:
    await state.update_data(
        service_id=service["id"],
        service_record=service,
        service_name=service["name"],
        service_price=service["price"],
        duration_minutes=service["duration_minutes"],
        staff_names={str(staff["id"]): staff["name"] for staff in staffs},
        staff_records={str(staff["id"]): staff for staff in staffs},
    )


async def _show_service_detail(
    callback: CallbackQuery,
    state: FSMContext,
    service_id: int,
    *,
    back: str = "view_services",
    booking: bool = False,
) -> None:
    service, staffs = await _service_and_staffs(service_id)
    if service is None:
        await show(callback.message, ui.service_gone())
        return
    await _remember_service(state, service, staffs)
    if booking and service.get("is_active") is not False:
        await state.set_state(BookingStates.choosing_staff)
    elif booking:
        await state.clear()
    await show(callback.message, ui.service_detail(service, staffs, back=back))


async def _appointments_screen(user) -> Screen:
    profile = await get_client_profile(user.id, user.first_name, user.username)
    client_id = profile["client"]["id"]
    appointments = await api_request("GET", f"/api/v1/clients/{client_id}/appointments/")
    if not appointments:
        return ui.no_appointments()
    parsed = [parse_appt(a, utc_to_local) for a in appointments]
    return ui.my_appointments(parsed, _today())


async def _show_staffs(callback: CallbackQuery, state: FSMContext) -> None:
    """Показать выбор мастера для услуги, уже сохранённой в состоянии."""
    data = await state.get_data()
    service_id = data.get("service_id")
    if not service_id:
        await show(callback.message, failure_screen("Не выбрана услуга, начните заново", _menu_only()))
        await state.clear()
        return
    service, staffs = await _service_and_staffs(service_id)
    if service is None:
        await show(callback.message, ui.service_gone())
        await state.clear()
        return
    await _remember_service(state, service, staffs)

    if not staffs:
        await show(callback.message, ui.no_staff())
        return

    await show(callback.message, ui.booking_staff_list(service, staffs))
    await state.set_state(BookingStates.choosing_staff)


# ───────────────────────── Команды и меню ─────────────────

@dp.callback_query(F.data == NOOP)
async def callback_noop(callback: CallbackQuery):
    """Неактивные кнопки (заголовки, разделители, номер страницы)."""
    await callback.answer()


@dp.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    """Обработчик команды /start"""
    from bot.utils.logger import logger
    logger.info("cmd_start_handler_called",
               user_id=message.from_user.id,
               username=message.from_user.username)

    await state.clear()

    # Проверяем, является ли пользователь владельцем по TG ID
    owner_tg_id = current_owner_tg_id.get() or getattr(bot_config, "owner_tg_id", None)
    is_owner = owner_tg_id is not None and message.from_user.id == owner_tg_id

    logger.info("start_handler_check",
               owner_tg_id=owner_tg_id,
               is_owner=is_owner,
               user_id=message.from_user.id)

    if is_owner:
        # Для владельца всегда показываем админ-панель (она сама обработает неактивную подписку)
        logger.info("start_handler_showing_admin_panel", user_id=message.from_user.id)
        await send_admin_panel(message)
        return

    # Для обычных клиентов
    try:
        profile = await get_client_profile(
            message.from_user.id,
            message.from_user.first_name,
            message.from_user.username,
        )
    except SubscriptionInactiveError:
        await send(message, ui.service_unavailable())
        return
    except APIRequestError as exc:
        await send(message, api_error_screen(exc, "Не получилось загрузить меню", _menu_only()))
        return

    await send(message, await _home_screen(message.from_user, profile=profile))


@dp.callback_query(F.data == "back_to_main")
async def callback_back_to_main(callback: CallbackQuery, state: FSMContext):
    """Вернуться в главное меню"""
    await state.clear()
    await callback.answer()
    try:
        await show(callback.message, await _home_screen(callback.from_user))
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить меню", _menu_only()))


@dp.callback_query(F.data == "business_about")
async def callback_business_about(callback: CallbackQuery):
    await callback.answer()
    try:
        profile = await get_client_profile(
            callback.from_user.id,
            callback.from_user.first_name,
            callback.from_user.username,
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить информацию о бизнесе", _menu_only()))
        return
    await show(
        callback.message,
        ui.about_business(profile.get("business_name"), profile.get("business_bio")),
    )


@dp.callback_query(F.data == "cancel")
async def callback_cancel(callback: CallbackQuery, state: FSMContext):
    """Отмена действия и возврат в главное меню (в т.ч. отмена из календаря)"""
    await state.clear()
    await callback.answer("Отменено")
    try:
        await show(callback.message, await _home_screen(callback.from_user, with_upcoming=False))
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить меню", _menu_only()))


@dp.callback_query(F.data == "view_services")
async def callback_view_services(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    try:
        screen, _ = await _services_screen()
        await show(callback.message, screen)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить услуги", _menu_only()))


@dp.callback_query(F.data.regexp(r"^catalog_service:\d+$"))
async def callback_catalog_service(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        service_id = int(callback.data.split(":")[1])
        await _show_service_detail(callback, state, service_id)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить услугу", _menu_only()))


@dp.callback_query(F.data.regexp(r"^preview_staff:\d+:\d+$"))
async def callback_preview_staff(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        _, raw_service_id, raw_staff_id = callback.data.split(":")
        service_id, staff_id = int(raw_service_id), int(raw_staff_id)
        service, staffs = await _service_and_staffs(service_id)
        staff = next((item for item in staffs if item.get("id") == staff_id), None)
        if service is None or staff is None:
            await show(callback.message, ui.service_gone())
            return
        await show(
            callback.message,
            ui.staff_detail(service, staff, back=f"catalog_service:{service_id}"),
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить данные мастера", _menu_only()))


@dp.callback_query(F.data.regexp(r"^choose_booking_staff:\d+$"))
async def callback_choose_booking_staff(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        service_id = int(callback.data.split(":")[1])
        service, staffs = await _service_and_staffs(service_id)
        if service is None:
            await show(callback.message, ui.service_gone())
            return
        if not staffs:
            await show(callback.message, ui.no_staff())
            return
        await _remember_service(state, service, staffs)
        await state.set_state(BookingStates.choosing_staff)
        await show(callback.message, ui.booking_staff_list(service, staffs))
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить мастеров", _menu_only()))


@dp.callback_query(F.data.regexp(r"^rebook_service:\d+$"))
async def callback_rebook_service(callback: CallbackQuery, state: FSMContext):
    """Restart a cancelled appointment directly at choosing an available staff member."""
    await callback.answer()
    try:
        service_id = int(callback.data.split(":")[1])
        await state.clear()
        service, staffs = await _service_and_staffs(service_id)
        if service is None:
            await show(callback.message, ui.service_gone())
            return
        if service.get("is_active") is False:
            await show(callback.message, ui.service_detail(service, [], back="view_services"))
            return
        if not staffs:
            await show(callback.message, ui.no_staff())
            return
        await _remember_service(state, service, staffs)
        await state.set_state(BookingStates.choosing_staff)
        await show(callback.message, ui.booking_staff_list(service, staffs))
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить мастеров", _menu_only()))


# ───────────────────────── Запись: шаг 1 — услуга ─────────

@dp.callback_query(F.data == "book_service")
async def callback_book_service(callback: CallbackQuery, state: FSMContext):
    """Начало процесса записи через callback"""
    await callback.answer()
    try:
        await state.clear()
        screen, _ = await _services_screen()
        await show(callback.message, screen)
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
    except (APIRequestError, TelegramAPIError, OSError, ValueError) as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить услуги", _menu_only()))


@dp.message(Command("book"))
async def cmd_book(message: Message, state: FSMContext):
    """Начало процесса записи"""
    try:
        await state.clear()
        screen, _ = await _services_screen()
        await send(message, screen)
    except SubscriptionInactiveError:
        await send(message, ui.service_unavailable())
    except (APIRequestError, TelegramAPIError, OSError, ValueError) as e:
        await send(message, api_error_screen(e, "Не получилось загрузить услуги", _menu_only()))


# ───────────────────────── Запись: шаг 2 — мастер ─────────

@dp.callback_query(F.data.startswith("service_"))
async def process_service_selection(callback: CallbackQuery, state: FSMContext):
    """Показать карточку услуги при выборе услуги для записи."""
    await callback.answer()
    try:
        service_id = int(callback.data.split("_")[1])
        await _show_service_detail(callback, state, service_id, back="book_service", booking=True)
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
        await state.clear()
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить мастеров", _menu_only()))


@dp.callback_query(F.data == "back_to_staff")
async def handle_back_to_staff(callback: CallbackQuery, state: FSMContext):
    """Вернуться к выбору мастера"""
    await callback.answer()
    try:
        await _show_staffs(callback, state)
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
        await state.clear()
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить мастеров", _menu_only()))


# ───────────────────────── Запись: шаг 3 — день ───────────

@dp.callback_query(F.data.regexp(r"^staff_\d+$"))
async def process_staff_selection(callback: CallbackQuery, state: FSMContext):
    """Показать карточку мастера, выбранного в процессе записи."""
    await callback.answer()
    data = await state.get_data()
    service_id = data.get("service_id")
    try:
        staff_id = int(callback.data.split("_")[1])
    except (ValueError, IndexError):
        await show(callback.message, failure_screen("Не получилось определить мастера", _menu_only()))
        return
    if not service_id:
        await show(callback.message, failure_screen("Не выбрана услуга, начните заново", _menu_only()))
        await state.clear()
        return
    try:
        service, staffs = await _service_and_staffs(service_id)
        staff = next((item for item in staffs if item.get("id") == staff_id), None)
        if service is None:
            await show(callback.message, ui.service_gone())
            await state.clear()
            return
        if not staff:
            await _remember_service(state, service, staffs)
            await show(callback.message, ui.no_staff())
            return
        await _remember_service(state, service, staffs)
        await state.update_data(staff_id=staff_id, staff_name=staff.get("name", ""))
        await show(
            callback.message,
            ui.staff_detail(service, staff, back=f"catalog_service:{service_id}"),
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить данные мастера", _menu_only()))


@dp.callback_query(F.data.regexp(r"^book_staff:\d+:\d+$"))
async def callback_book_staff(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        _, raw_service_id, raw_staff_id = callback.data.split(":")
        service_id, staff_id = int(raw_service_id), int(raw_staff_id)
        service, staffs = await _service_and_staffs(service_id)
        staff = next((item for item in staffs if item.get("id") == staff_id), None)
        if service is None or staff is None:
            await show(callback.message, ui.service_gone())
            return
        await _remember_service(state, service, staffs)
        await state.update_data(booking_flow=True)
        await _start_booking_for_staff(callback, state, service, staff)
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
        await state.clear()
    except APIRequestError as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить свободные дни", _menu_only()))


async def _start_booking_for_staff(
    callback: CallbackQuery,
    state: FSMContext,
    service: dict,
    staff: dict,
) -> None:
    service_id = service["id"]
    staff_id = staff["id"]
    await state.update_data(
        service_id=service_id,
        staff_id=staff_id,
        staff_name=staff.get("name", ""),
        booking_flow=True,
        date_page=0,
    )
    try:
        free_days = await api_request(
            "GET",
            f"/api/v1/staffs/{staff_id}/free-days/",
            params={"service_id": service_id},
        )
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
        await state.clear()
        return
    except APIRequestError as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить свободные дни", _menu_only()))
        await state.clear()
        return

    if isinstance(free_days, dict) and "detail" in free_days:
        await show(callback.message, failure_screen("Не получилось загрузить свободные дни", _menu_only()))
        await state.clear()
        return
    if isinstance(free_days, dict):
        free_days = free_days.get("days", []) or list(free_days.values())
    if not free_days or not isinstance(free_days, list):
        state_data = await state.get_data()
        if state_data.get("reschedule_appointment_id"):
            await state.clear()
            await show(callback.message, failure_screen(
                "У текущего мастера пока нет свободных дней для переноса.",
                keyboard([primary("Мои записи", "my_appointments")]),
            ))
            return
        await show(callback.message, ui.no_free_days())
        return

    available_dates = [
        date_value
        for day in free_days
        if (date_value := day.get("date") if isinstance(day, dict) else str(day))
    ]
    now = local_now()
    max_month, max_year = (1, now.year + 1) if now.month == 12 else (now.month + 1, now.year)
    await state.update_data(
        available_dates=available_dates,
        calendar_month=now.month,
        calendar_year=now.year,
        min_calendar_month=now.month,
        min_calendar_year=now.year,
        max_calendar_month=max_month,
        max_calendar_year=max_year,
    )
    data = await state.get_data()
    await show(callback.message, await _calendar_screen(data, now.year, now.month))
    await state.set_state(BookingStates.choosing_date)


@dp.callback_query(F.data == "prev_month")
async def handle_prev_month(callback: CallbackQuery, state: FSMContext):
    """Handle previous month navigation"""
    data = await state.get_data()
    now = local_now()
    current_month = data.get("calendar_month", now.month)
    current_year = data.get("calendar_year", now.year)
    min_ym, _ = _bounds(data)

    # Move to previous month
    if current_month == 1:
        current_month, current_year = 12, current_year - 1
    else:
        current_month -= 1

    # Prevent going before minimum month
    if (current_year, current_month) < min_ym:
        await callback.answer("Нельзя выбирать даты раньше этого месяца")
        return

    await state.update_data(calendar_month=current_month, calendar_year=current_year)
    screen = await _calendar_screen(data, current_year, current_month)
    await callback.message.edit_reply_markup(reply_markup=screen.markup)
    await callback.answer()


@dp.callback_query(F.data == "next_month")
async def handle_next_month(callback: CallbackQuery, state: FSMContext):
    """Handle next month navigation"""
    data = await state.get_data()
    now = local_now()
    current_month = data.get("calendar_month", now.month)
    current_year = data.get("calendar_year", now.year)
    _, max_ym = _bounds(data)

    # Move to next month
    if current_month == 12:
        current_month, current_year = 1, current_year + 1
    else:
        current_month += 1

    # Limit navigation to current month + 1 month ahead
    if (current_year, current_month) > max_ym:
        await callback.answer("Запись возможна только на 1 месяц вперёд")
        return

    await state.update_data(calendar_month=current_month, calendar_year=current_year)
    screen = await _calendar_screen(data, current_year, current_month)
    await callback.message.edit_reply_markup(reply_markup=screen.markup)
    await callback.answer()


# ───────────────────────── Запись: шаг 4 — время ──────────

@dp.callback_query(SimpleCalendarCallback.filter())
async def process_calendar_selection(callback: CallbackQuery, callback_data: SimpleCalendarCallback, state: FSMContext):
    """Обработка выбора даты в календаре"""
    if callback_data.act == DialogCalAct.ignore:
        await callback.answer(cache_time=60)
        return

    if callback_data.act == DialogCalAct.day:
        await callback.answer()
        selected = datetime(
            int(callback_data.year),
            int(callback_data.month),
            int(callback_data.day),
        )
        selected_date = selected.strftime("%Y-%m-%d")
        await state.update_data(date=selected_date)

        data = await state.get_data()
        staff_id = data.get("staff_id")
        service_id = data.get("service_id")
        if not service_id or not staff_id:
            await show(callback.message, failure_screen("Не выбрана услуга или мастер, начните заново", _menu_only()))
            await state.clear()
            return

        try:
            free_slots = await api_request(
                "GET",
                f"/api/v1/staffs/{staff_id}/free-slots/",
                params={"date": selected_date, "service_id": service_id},
            )
        except Exception:
            await show(callback.message, failure_screen("Не получилось загрузить свободное время", _menu_only()))
            await state.clear()
            return

        if not free_slots:
            await show(callback.message, ui.no_slots_for_day())
            return

        if isinstance(free_slots, dict) and "detail" in free_slots:
            await show(callback.message, failure_screen("Не получилось загрузить свободное время", _menu_only()))
            await state.clear()
            return

        times = []
        time_values = []  # Store ISO datetime values
        for slot in free_slots:
            if isinstance(slot, dict):
                if slot.get("status") == "busy":
                    continue
                slot_value = slot.get("start_time") or slot.get("time") or slot.get("slot")
            else:
                slot_value = slot

            if not slot_value:
                continue

            try:
                dt = datetime.fromisoformat(str(slot_value))
            except Exception:
                continue

            times.append(utc_to_local(dt).strftime("%H:%M"))
            time_values.append(str(slot_value))  # Store original ISO value

        if not times:
            await show(callback.message, ui.no_slots_for_day())
            return

        await state.update_data(available_times=times, available_slots=time_values)
        await show(callback.message, ui.slots_screen(
            times, **_ctx(data), day=selected.date(), today=_today(),
        ))
        await state.set_state(BookingStates.choosing_time)
        return


@dp.callback_query(F.data == "cancel_timesheet")
async def handle_timesheet_cancel(callback: CallbackQuery, state: FSMContext):
    """Назад к календарю (из выбора времени)"""
    data = await state.get_data()
    now = local_now()
    year = data.get("calendar_year", now.year)
    month = data.get("calendar_month", now.month)

    await show(callback.message, await _calendar_screen(data, year, month))
    await state.set_state(BookingStates.choosing_date)
    await callback.answer()


# ───────────────────────── Запись: шаг 5 — контакты ───────

@dp.callback_query(F.data.startswith("time_slot_"))
async def process_timesheet_selection(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора времени"""
    await callback.answer()

    try:
        slot_idx = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        await show(callback.message, failure_screen("Не получилось определить выбранное время", _menu_only()))
        await state.clear()
        return

    data = await state.get_data()
    available_slots = data.get("available_slots", [])
    duration_minutes = data.get("duration_minutes", 60)

    if slot_idx < 0 or slot_idx >= len(available_slots):
        await show(callback.message, failure_screen("Это время больше недоступно", _menu_only()))
        await state.clear()
        return

    start_time_str = available_slots[slot_idx]

    try:
        start_time = datetime.fromisoformat(str(start_time_str))
    except Exception:
        await show(callback.message, failure_screen("Не получилось обработать выбранное время", _menu_only()))
        await state.clear()
        return

    end_time = start_time + timedelta(minutes=duration_minutes)

    await state.update_data(
        start_time=start_time.isoformat(),
        end_time=end_time.isoformat(),
        ui_msg_id=callback.message.message_id,  # экран, который будем обновлять при вводе текста
    )

    data = await state.get_data()
    appointment_id = data.get("reschedule_appointment_id")
    if appointment_id is not None:
        try:
            result = await api_request(
                "POST",
                f"/api/v1/appointments/{appointment_id}/reschedule/",
                {
                    "client_tg_id": callback.from_user.id,
                    "expected_start_time": data["expected_start_time"],
                    "start_time": start_time.isoformat(),
                },
            )
            if not isinstance(result, dict) or result.get("appointment_id") != appointment_id:
                raise APIRequestError("API_ERROR", "Appointment reschedule response is invalid")
        except APIRequestError as exc:
            if exc.status == 409:
                try:
                    profile = await get_client_profile(
                        callback.from_user.id,
                        callback.from_user.first_name,
                        callback.from_user.username,
                    )
                    client_id = profile["client"]["id"]
                    appointments = await api_request(
                        "GET",
                        f"/api/v1/clients/{client_id}/appointments/",
                    )
                    current_appointment = next(
                        (
                            item for item in appointments or []
                            if isinstance(item, dict)
                            and item.get("id") == appointment_id
                            and item.get("client_tg_id") == callback.from_user.id
                        ),
                        None,
                    )
                    if (
                        current_appointment is None
                        or current_appointment.get("service_id") != data["service_id"]
                        or current_appointment.get("staff_id") != data["staff_id"]
                    ):
                        await state.clear()
                        await show(callback.message, failure_screen(
                            "Запись уже изменилась или отменена. Обновите список записей.",
                            keyboard([primary("Мои записи", "my_appointments")]),
                        ))
                        return
                    await state.update_data(
                        expected_start_time=current_appointment["start_time"],
                    )
                    free_slots = await api_request(
                        "GET",
                        f"/api/v1/staffs/{data['staff_id']}/free-slots/",
                        params={"date": data["date"], "service_id": data["service_id"]},
                    )
                    refreshed_times = []
                    refreshed_slots = []
                    for slot in free_slots if isinstance(free_slots, list) else []:
                        if isinstance(slot, dict):
                            if slot.get("status") == "busy":
                                continue
                            slot_value = slot.get("start_time") or slot.get("time") or slot.get("slot")
                        else:
                            slot_value = slot
                        if slot_value:
                            try:
                                slot_time = datetime.fromisoformat(str(slot_value))
                            except ValueError:
                                continue
                            refreshed_times.append(utc_to_local(slot_time).strftime("%H:%M"))
                            refreshed_slots.append(str(slot_value))
                    if not refreshed_slots:
                        await state.set_state(BookingStates.choosing_date)
                        await show(callback.message, ui.no_slots_for_day())
                        return
                    await state.update_data(
                        available_times=refreshed_times,
                        available_slots=refreshed_slots,
                    )
                    await state.set_state(BookingStates.choosing_time)
                    await show(callback.message, ui.slots_screen(
                        refreshed_times,
                        **_ctx(data),
                        day=date.fromisoformat(data["date"]),
                        today=_today(),
                    ))
                    return
                except (APIRequestError, SubscriptionInactiveError, KeyError, TypeError) as refresh_error:
                    await show(callback.message, api_error_screen(
                        refresh_error,
                        "Время уже недоступно. Не получилось обновить список слотов",
                        _menu_only(),
                    ))
                    return
            await show(callback.message, api_error_screen(exc, "Не получилось перенести запись", _menu_only()))
            return
        except SubscriptionInactiveError:
            await show(callback.message, ui.service_unavailable())
            return
        except Exception as exc:
            await show(callback.message, api_error_screen(exc, "Не получилось перенести запись", _menu_only()))
            return

        await state.clear()
        await show(callback.message, ui.appointment_rescheduled())
        return

    await show(callback.message, ui.ask_name(
        first_name=callback.from_user.first_name, **_ctx(data), **_slot_ctx(data),
    ))
    await state.set_state(BookingStates.entering_name)


@dp.callback_query(F.data == "back_to_times")
async def handle_back_to_times(callback: CallbackQuery, state: FSMContext):
    """Назад к выбору времени (с экрана ввода имени)"""
    await callback.answer()
    data = await state.get_data()
    times = data.get("available_times")
    selected = data.get("date")
    if not times or not selected:
        await show(callback.message, failure_screen("Данные записи потерялись, начните заново", _menu_only()))
        await state.clear()
        return

    await show(callback.message, ui.slots_screen(
        times, **_ctx(data), day=date.fromisoformat(selected), today=_today(),
    ))
    await state.set_state(BookingStates.choosing_time)


async def _is_review_reply(message: Message) -> bool:
    if not message.reply_to_message:
        return False
    state = FSMContext(
        storage=dp.storage,
        key=StorageKey(
            bot_id=message.bot.id,
            chat_id=message.chat.id,
            user_id=message.from_user.id,
        ),
    )
    pending = (await state.get_data()).get("pending_reviews") or {}
    return str(message.reply_to_message.message_id) in pending


@dp.message(F.reply_to_message, _is_review_reply)
async def process_review_reply(message: Message):
    """Сохранить текстовый ответ на конкретный запрос отзыва."""
    state = FSMContext(
        storage=dp.storage,
        key=StorageKey(
            bot_id=message.bot.id,
            chat_id=message.chat.id,
            user_id=message.from_user.id,
        ),
    )
    prompt_id = str(message.reply_to_message.message_id)
    data = await state.get_data()
    pending = dict(data.get("pending_reviews") or {})
    review = pending.get(prompt_id)
    if not review:
        return
    text = (message.text or "").strip()
    if not text:
        await message.answer("Отправьте отзыв текстом или нажмите «Не оставлять отзыв».")
        return
    if len(text) > 4000:
        await message.answer("Отзыв слишком длинный. Отправьте не более 4000 символов.")
        return
    try:
        await api_request(
            "POST",
            review["review_endpoint"],
            {
                "appointment_id": review["appointment_id"],
                "client_tg_id": message.from_user.id,
                "text": text,
            },
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await message.answer(
            "Не удалось сохранить отзыв. Ответьте на запрос ещё раз, чтобы повторить."
        )
        from bot.utils.logger import logger

        logger.error(
            "review_submission_failed",
            appointment_id=review["appointment_id"],
            user_id=message.from_user.id,
            error=str(exc),
        )
        return
    pending.pop(prompt_id, None)
    await state.update_data(pending_reviews=pending)
    await message.answer("Спасибо за отзыв!")


@dp.callback_query(F.data.regexp(r"^review_skip:\d+$"))
async def skip_review_request(callback: CallbackQuery):
    appointment_id = int(callback.data.split(":")[1])
    state = FSMContext(
        storage=dp.storage,
        key=StorageKey(
            bot_id=callback.message.bot.id,
            chat_id=callback.message.chat.id,
            user_id=callback.from_user.id,
        ),
    )
    data = await state.get_data()
    pending = dict(data.get("pending_reviews") or {})
    prompt_id = next(
        (
            key for key, value in pending.items()
            if value.get("appointment_id") == appointment_id
        ),
        None,
    )
    if prompt_id is None:
        await callback.answer("Запрос отзыва уже не активен", show_alert=True)
        return
    review = pending[prompt_id]
    try:
        await api_request(
            "POST",
            review["review_endpoint"],
            {
                "appointment_id": appointment_id,
                "client_tg_id": callback.from_user.id,
                "text": "",
            },
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        from bot.utils.logger import logger

        logger.error(
            "review_skip_failed",
            appointment_id=appointment_id,
            user_id=callback.from_user.id,
            error=str(exc),
        )
        await callback.answer("Не удалось сохранить ответ. Попробуйте ещё раз.", show_alert=True)
        return
    pending.pop(prompt_id, None)
    await state.update_data(pending_reviews=pending)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Спасибо, ответ сохранён")


@dp.callback_query(F.data.regexp(r"^appointment_(confirm|decline):\d+$"))
async def process_appointment_confirmation(callback: CallbackQuery):
    action_part, appointment_id = callback.data.split(":", 1)
    action = action_part.removeprefix("appointment_")
    endpoint = f"/api/v1/appointments/{appointment_id}/confirmation/"
    try:
        result = await api_request(
            "POST",
            endpoint,
            {
                "client_tg_id": callback.from_user.id,
                "action": "confirm" if action == "confirm" else "decline",
            },
        )
        if not isinstance(result, dict) or result.get("appointment_id") != int(appointment_id):
            raise APIRequestError("API_ERROR", "Appointment confirmation response is invalid")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        from bot.utils.logger import logger

        logger.error(
            "appointment_confirmation_failed",
            appointment_id=appointment_id,
            user_id=callback.from_user.id,
            error=str(exc),
        )
        await callback.answer("Не удалось обновить запись. Попробуйте ещё раз.", show_alert=True)
        return

    text = (
        "Спасибо! Визит подтверждён."
        if action == "confirm"
        else "Вы отказались от визита. Запись отменена."
    )
    await callback.message.edit_text(text, reply_markup=None, parse_mode=None)
    await callback.answer("Ответ сохранён")


async def _after_name(state: FSMContext, client_name: str) -> Screen:
    """Имя принято — переходим к телефону."""
    await state.update_data(client_name=client_name)
    await state.set_state(BookingStates.entering_phone)
    data = await state.get_data()
    return ui.ask_phone(name=client_name, **_ctx(data), **_slot_ctx(data))


@dp.message(BookingStates.entering_name)
async def process_name_entry(message: Message, state: FSMContext):
    """Обработка ввода имени клиента после выбора времени"""
    if await handle_widget_name_entry(message, state):
        return
    client_name = (message.text or "").strip()
    if not client_name:
        data = await state.get_data()
        await flow_reply(message, state, ui.ask_name(
            first_name=message.from_user.first_name, **_ctx(data), **_slot_ctx(data),
            error="Пожалуйста, введите ваше имя для записи",
        ))
        return

    await flow_reply(message, state, await _after_name(state, client_name))


@dp.callback_query(F.data == "use_tg_name")
async def process_use_tg_name(callback: CallbackQuery, state: FSMContext):
    """Быстрый ввод: записать на имя из Telegram"""
    if await state.get_state() != BookingStates.entering_name.state:
        await callback.answer("Эта кнопка больше не активна")
        return

    client_name = (callback.from_user.first_name or "").strip()
    if not client_name:
        await callback.answer("Не удалось определить имя — введите его вручную", show_alert=True)
        return

    await callback.answer()
    await flow_reply(callback.message, state, await _after_name(state, client_name))


@dp.message(BookingStates.entering_phone)
async def process_phone_entry(message: Message, state: FSMContext):
    """Обработка ввода номера телефона и создание записи"""
    if await handle_widget_phone_entry(message, state):
        return
    data = await state.get_data()

    if (message.text or "").strip() == "Отмена":
        await flow_reply(message, state, ui.booking_cancelled())
        await state.clear()
        return

    phone = phone_from_message(message)
    if not phone or len(phone) < 10:
        await flow_reply(message, state, ui.ask_phone(
            name=data.get("client_name") or "", **_ctx(data), **_slot_ctx(data),
            error="Поделитесь своим номером кнопкой или введите номер ещё раз.",
        ))
        return

    client_name = data.get("client_name")
    start_time = data.get("start_time")
    end_time = data.get("end_time")
    service_id = data.get("service_id")
    staff_id = data.get("staff_id")

    async def finish(screen: Screen):
        screen.reply_keyboard = ui.ReplyKeyboardRemove()
        await flow_reply(message, state, screen)
        await state.clear()

    if not start_time or not end_time or not service_id or not staff_id or not client_name:
        await finish(failure_screen("Не удалось восстановить данные записи, начните заново", _menu_only()))
        return

    try:
        client_response = await api_request(
            "POST",
            "/api/v1/clients/get-or-create/",
            params={"tg_id": message.from_user.id, "client_name": client_name, "phone": phone}
        )
    except Exception as e:
        await finish(api_error_screen(e, "Не получилось сохранить ваши данные", _menu_only()))
        return

    client_id = None
    if isinstance(client_response, dict):
        client_data = client_response.get("client")
        if isinstance(client_data, dict):
            client_id = client_data.get("id")

    if not client_id:
        await finish(failure_screen("Не получилось определить ваш профиль, попробуйте ещё раз", _menu_only()))
        return

    appointment_data = {
        "client_id": client_id,
        "staff_id": staff_id,
        "client_name": client_name,
        "service_id": service_id,
        "start_time": start_time,
        "end_time": end_time
    }

    try:
        result = await api_request("POST", "/api/v1/appointments/create/", appointment_data)
    except Exception as e:
        if "APPOINTMENT_LIMIT_REACHED" in str(e):
            await finish(ui.appointment_limit())
        else:
            await finish(api_error_screen(e, "Не получилось создать запись", _menu_only()))
        return

    # Конвертируем в локальное время для отображения
    start_local = utc_to_local(datetime.fromisoformat(start_time))
    end_local = utc_to_local(datetime.fromisoformat(end_time))

    await finish(ui.booked(
        service=result["service"]["name"],
        price=result["service"]["price"],
        staff=result["staff"]["name"],
        start=start_local,
        end=end_local,
        today=_today(),
    ))


# ───────────────────────── Мои записи ─────────────────────

@dp.callback_query(F.data == "my_appointments")
async def callback_my_appointments(callback: CallbackQuery):
    """Показать записи клиента через callback"""
    await callback.answer()
    try:
        await show(callback.message, await _appointments_screen(callback.from_user))
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить записи", _menu_only()))


@dp.message(Command("my_appointments"))
async def cmd_my_appointments(message: Message):
    """Показать записи клиента"""
    try:
        await send(message, await _appointments_screen(message.from_user))
    except SubscriptionInactiveError:
        await send(message, ui.service_unavailable())
    except Exception as e:
        await send(message, api_error_screen(e, "Не получилось загрузить записи", _menu_only()))


@dp.callback_query(F.data.regexp(r"^view_appointment_\d+$"))
async def process_view_appointment(callback: CallbackQuery, state: FSMContext):
    appointment_id = int(callback.data.rsplit("_", 1)[1])
    await callback.answer()
    await state.clear()
    try:
        profile = await get_client_profile(
            callback.from_user.id,
            callback.from_user.first_name,
            callback.from_user.username,
        )
        client_id = profile["client"]["id"]
        appointments = await api_request(
            "GET",
            f"/api/v1/clients/{client_id}/appointments/",
        )
        appointment_data = next(
            (
                item for item in appointments or []
                if isinstance(item, dict)
                and item.get("id") == appointment_id
                and item.get("client_id") == client_id
            ),
            None,
        )
        if appointment_data is None:
            await show(callback.message, ui.appointment_not_found())
            return

        appointment = parse_appt(appointment_data, utc_to_local)
        await show(callback.message, ui.appointment_detail(appointment, _today()))
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
    except Exception as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось открыть запись", _menu_only()))


@dp.callback_query(F.data.regexp(r"^reschedule_appointment_\d+$"))
async def process_reschedule_appointment(callback: CallbackQuery, state: FSMContext):
    appointment_id = int(callback.data.rsplit("_", 1)[1])
    await callback.answer()
    await state.clear()

    try:
        profile = await get_client_profile(
            callback.from_user.id,
            callback.from_user.first_name,
            callback.from_user.username,
        )
        client_id = profile["client"]["id"]
        appointments = await api_request(
            "GET",
            f"/api/v1/clients/{client_id}/appointments/",
        )
        appointment = next(
            (
                item for item in appointments or []
                if isinstance(item, dict)
                and item.get("id") == appointment_id
                and item.get("client_tg_id") == callback.from_user.id
            ),
            None,
        )
        if appointment is None:
            await show(callback.message, failure_screen("Запись не найдена или уже недоступна", _menu_only()))
            return

        service_id = appointment.get("service_id")
        staff_id = appointment.get("staff_id")
        expected_start_time = appointment.get("start_time")
        if not service_id or not staff_id or not expected_start_time:
            await show(callback.message, failure_screen("Не удалось определить данные записи", _menu_only()))
            return
        if utc_to_local(datetime.fromisoformat(expected_start_time)) <= local_now():
            await show(callback.message, failure_screen(
                "Перенести можно только запись, которая ещё не началась.",
                _menu_only(),
            ))
            return

        service, staffs = await _service_and_staffs(service_id)
        staff = next((item for item in staffs if item.get("id") == staff_id), None)
        if service is None or staff is None:
            await show(callback.message, failure_screen("Услуга или мастер больше недоступны", _menu_only()))
            return

        await _remember_service(state, service, staffs)
        await state.update_data(
            reschedule_appointment_id=appointment_id,
            expected_start_time=expected_start_time,
        )
        await _start_booking_for_staff(callback, state, service, staff)
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
    except (APIRequestError, KeyError, TypeError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось начать перенос записи", _menu_only()))
    except Exception as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось начать перенос записи", _menu_only()))


@dp.callback_query(F.data.startswith("cancel_appointment_"))
async def process_cancel_appointment(callback: CallbackQuery):
    """Запрос подтверждения отмены записи"""
    appointment_id = int(callback.data.split("_")[2])
    await callback.answer()
    await show(callback.message, ui.confirm_cancel(appointment_id))


@dp.callback_query(F.data.startswith("confirm_cancel_"))
async def process_confirm_cancel_appointment(callback: CallbackQuery):
    """Подтверждённая отмена существующей записи"""
    appointment_id = int(callback.data.split("_")[2])

    try:
        # Получаем client_id
        client_data = await get_client_profile(
            callback.from_user.id,
            callback.from_user.first_name,
            callback.from_user.username,
        )
        client_id = client_data["client"]["id"] if client_data and "client" in client_data else None

        if not client_id:
            await show(callback.message, failure_screen("Не удалось определить ваш профиль", _menu_only()))
            return

        await api_request("POST", f"/api/v1/clients/{client_id}/appointments/{appointment_id}/")

        await callback.answer("Запись отменена")
        await show(callback.message, ui.cancelled())
    except SubscriptionInactiveError:
        await show(callback.message, ui.service_unavailable())
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось отменить запись", _menu_only()))
