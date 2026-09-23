# Клиентские хендлеры - команды для обычных пользователей

from datetime import datetime, timedelta
import calendar
import html
from aiogram import F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from aiogram_uptodate.schemas import (
    DialogCalendarCallback,
    DialogCalAct,
)

from bot.handlers.admin import send_admin_panel
from bot.init_bot import dp
from bot.keyboards.client import get_client_main_menu, get_back_to_menu_keyboard
from bot.states import BookingStates
from bot.utils import api_request, get_client_profile, utc_to_local, format_time
from bot.utils.api import SubscriptionInactiveError
from bot.utils.context import current_owner_tg_id
from bot.config.config import bot_config

MONTHS_RU = [
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"
]

WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

# Единый текст приветствия, чтобы не дублировать в 3 местах
def welcome_text(first_name: str) -> str:
    return (
        f"👋 <b>Привет, {first_name}!</b>\n\n"
        "Здесь можно быстро записаться на услугу "
        "или посмотреть свои текущие записи."
    )


# Человеческая обёртка для технических ошибок API
def friendly_error_text(prefix: str = "Не получилось выполнить действие") -> str:
    return (
        f"❌ <b>{prefix}</b>\n\n"
        "Похоже, что-то пошло не так. Попробуйте ещё раз через минуту."
    )


class SimpleCalendarCallback(DialogCalendarCallback, prefix="simple_cal"):
    pass


class ClientDialogCalendar:
    ignore_callback = SimpleCalendarCallback(
        act=DialogCalAct.ignore, year=0, month=0, day=0
    ).pack()

    # Month navigation callbacks
    prev_month_callback = f"prev_month"
    next_month_callback = f"next_month"
    cancel_callback = f"cancel"

    async def start_calendar(
        self,
        available_dates: list = None,
        display_year: int = None,
        display_month: int = None,
    ) -> InlineKeyboardMarkup:
        """Creates simplified calendar showing 1 month with navigation"""

        if display_year is None:
            display_year = datetime.now().year
        if display_month is None:
            display_month = datetime.now().month

        kb = []

        # Show only current month
        # Month header with Russian month name (centered)
        month_header = [
            InlineKeyboardButton(
                text=f"📅 {MONTHS_RU[display_month - 1]} {display_year}",
                callback_data=self.ignore_callback
            )
        ]
        kb.append(month_header)

        # Weekday row
        weekday_row = [
            InlineKeyboardButton(text=day, callback_data=self.ignore_callback)
            for day in WEEKDAYS_RU
        ]
        kb.append(weekday_row)

        # Days in month
        month_cal = calendar.monthcalendar(display_year, display_month)
        for week in month_cal:
            week_row = []
            for day in week:
                if day == 0:
                    week_row.append(
                        InlineKeyboardButton(text=" ", callback_data=self.ignore_callback)
                    )
                else:
                    date_str = f"{display_year:04d}-{display_month:02d}-{day:02d}"
                    is_available = not available_dates or date_str in available_dates

                    if is_available:
                        week_row.append(
                            InlineKeyboardButton(
                                text=str(day),
                                callback_data=SimpleCalendarCallback(
                                    act=DialogCalAct.day, year=display_year, month=display_month, day=day
                                ).pack()
                            )
                        )
                    else:
                        week_row.append(
                            InlineKeyboardButton(
                                text="·",
                                callback_data=self.ignore_callback
                            )
                        )
            kb.append(week_row)

        # Navigation buttons (Previous and Next month)
        nav_row = [
            InlineKeyboardButton(text="◀️", callback_data=self.prev_month_callback),
            InlineKeyboardButton(text="▶️", callback_data=self.next_month_callback),
        ]
        kb.append(nav_row)

        # Back button
        kb.append([InlineKeyboardButton(text="❌ Отменить запись", callback_data=self.cancel_callback)])

        return InlineKeyboardMarkup(row_width=7, inline_keyboard=kb)


class ClientDialogTimeSheet:
    async def start_timesheet(
        self,
        available_times: list = None,
    ) -> InlineKeyboardMarkup:
        kb = []
        row = []
        for idx, time_str in enumerate(available_times or []):
            row.append(
                InlineKeyboardButton(
                    text=time_str,
                    callback_data=f"time_slot_{idx}",
                )
            )
            if len(row) == 4:
                kb.append(row)
                row = []
        if row:
            kb.append(row)
        # Add cancel button
        kb.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel_timesheet")])
        return InlineKeyboardMarkup(row_width=4, inline_keyboard=kb)


calendar_picker = ClientDialogCalendar()
timesheet_picker = ClientDialogTimeSheet()


@dp.message(Command("start"))
async def cmd_start(message: Message):
    """Обработчик команды /start"""
    from bot.utils.logger import logger
    logger.info("cmd_start_handler_called",
               user_id=message.from_user.id,
               username=message.from_user.username)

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
        client_data = await get_client_profile(message.from_user.id, message.from_user.first_name)

        await message.answer(
            welcome_text(message.from_user.first_name),
            reply_markup=get_client_main_menu(),
            parse_mode="HTML"
        )
    except SubscriptionInactiveError:
        await message.answer(
            "😔 <b>Сервис временно недоступен</b>\n\n"
            "Попробуйте обратиться чуть позже.",
            parse_mode="HTML"
        )
        return


@dp.callback_query(F.data == "book_service")
async def callback_book_service(callback: CallbackQuery, state: FSMContext):
    """Начало процесса записи через callback"""
    await callback.answer()
    try:
        # Получаем список услуг
        services = await api_request("GET", "/api/v1/services/")

        if not services:
            await callback.message.edit_text(
                "🤷 <b>Пока нет доступных услуг</b>\n\n"
                "Загляните чуть позже.",
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            return

        # Создаем клавиатуру с услугами
        buttons = []
        for service in services:
            buttons.append([InlineKeyboardButton(
                text=f"{service['name']} · {service['price']}₽ · {service['duration_minutes']} мин",
                callback_data=f"service_{service['id']}"
            )])

        # Добавляем кнопку отмены
        buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text(
            "📝 <b>Запись на услугу · Шаг 1 из 4</b>\n\n"
            "Выберите услугу, на которую хотите записаться:",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.set_state(BookingStates.choosing_service)
    except SubscriptionInactiveError:
        await callback.message.edit_text(
            "😔 <b>Сервис временно недоступен</b>\n\nПопробуйте обратиться чуть позже.",
            parse_mode="HTML"
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного и попробуйте снова.")
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить услуги"), parse_mode="HTML")


@dp.callback_query(F.data == "my_appointments")
async def callback_my_appointments(callback: CallbackQuery):
    """Показать записи клиента через callback"""
    await callback.answer()
    try:
        client_data = await get_client_profile(callback.from_user.id, callback.from_user.first_name)
        client_id = client_data["client"]["id"]

        appointments = await api_request("GET", f"/api/v1/clients/{client_id}/appointments/")

        if not appointments:
            await callback.message.edit_text(
                "🗒 <b>У вас пока нет записей</b>\n\n"
                "Когда запишетесь на услугу, она появится здесь.",
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            return

        # Формируем сообщение со списком записей
        text = "📋 <b>Ваши записи</b>\n\n"
        buttons = []

        for appointment in appointments:
            start_time = datetime.fromisoformat(appointment["start_time"])
            start_time_local = utc_to_local(start_time)
            date_str = start_time_local.strftime("%d.%m.%Y")
            time_str = start_time_local.strftime("%H:%M")

            text += (
                f"📅 <b>{date_str} в {time_str}</b>\n"
                f"✂️ {appointment['service']['name']}\n"
                f"👤 Мастер: {appointment['staff']['name']}\n"
                f"💰 {appointment['service']['price']}₽\n\n"
            )

            buttons.append([InlineKeyboardButton(
                text=f"❌ Отменить запись {date_str} в {time_str}",
                callback_data=f"cancel_appointment_{appointment['id']}"
            )])

        buttons.append([InlineKeyboardButton(text="◀️ Главное меню", callback_data="back_to_main")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
    except SubscriptionInactiveError:
        await callback.message.edit_text(
            "😔 <b>Сервис временно недоступен</b>\n\nПопробуйте обратиться чуть позже.",
            parse_mode="HTML"
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.")
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить записи"), parse_mode="HTML")


@dp.callback_query(F.data == "back_to_main")
async def callback_back_to_main(callback: CallbackQuery, state: FSMContext):
    """Вернуться в главное меню"""
    await state.clear()
    await callback.answer()

    await callback.message.edit_text(
        welcome_text(callback.from_user.first_name),
        reply_markup=get_client_main_menu(),
        parse_mode="HTML"
    )


@dp.message(Command("book"))
async def cmd_book(message: Message, state: FSMContext):
    """Начало процесса записи"""
    try:
        # Получаем список услуг
        services = await api_request("GET", "/api/v1/services/")

        if not services:
            await message.answer(
                "🤷 <b>Пока нет доступных услуг</b>\n\nЗагляните чуть позже.",
                parse_mode="HTML"
            )
            return

        # Создаем клавиатуру с услугами
        buttons = []
        for service in services:
            buttons.append([InlineKeyboardButton(
                text=f"✂️ {service['name']} · {service['price']}₽ · {service['duration_minutes']} мин",
                callback_data=f"service_{service['id']}"
            )])

        # Добавляем кнопку отмены
        buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await message.answer(
            "📝 <b>Запись на услугу · Шаг 1 из 4</b>\n\nВыберите услугу, на которую хотите записаться:",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.set_state(BookingStates.choosing_service)
    except SubscriptionInactiveError:
        await message.answer(
            "😔 <b>Сервис временно недоступен</b>\n\nПопробуйте обратиться чуть позже.",
            parse_mode="HTML"
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного и попробуйте снова.")
        else:
            await message.answer(friendly_error_text("Не получилось загрузить услуги"), parse_mode="HTML")


@dp.callback_query(F.data == "cancel")
async def callback_cancel(callback: CallbackQuery, state: FSMContext):
    """Отмена действия и возврат в главное меню (в т.ч. отмена из календаря)"""
    current_state = await state.get_state()
    await state.clear()
    await callback.answer("Отменено")

    text = welcome_text(callback.from_user.first_name)

    await callback.message.edit_text(
        text,
        reply_markup=get_client_main_menu(),
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("service_"))
async def process_service_selection(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора услуги"""
    try:
        service_id = int(callback.data.split("_")[1])

        # Получаем услугу, чтобы сохранить длительность
        services = await api_request("GET", "/api/v1/services/")
        service = next((s for s in services if s["id"] == service_id), None)
        if not service:
            await callback.message.edit_text(
                friendly_error_text("Эта услуга больше недоступна"),
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            return

        duration_minutes = service["duration_minutes"]
        await state.update_data(
            service_id=service_id,
            duration_minutes=duration_minutes,
            service_name=service["name"],
            service_price=service["price"],
        )

        # Получаем список мастеров ДЛЯ ЭТОЙ УСЛУГИ
        staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")

        if not staffs:
            await callback.message.edit_text(
                "🤷 <b>Пока нет мастеров для этой услуги</b>\n\n"
                "Попробуйте выбрать другую услугу.",
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        # Создаем клавиатуру с мастерами
        buttons = []
        for staff in staffs:
            buttons.append([InlineKeyboardButton(
                text=f"👤 {staff['name']} · {staff['role']}",
                callback_data=f"staff_{staff['id']}"
            )])

        # Добавляем кнопку отмены
        buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text(
            f"📝 <b>Запись на услугу · Шаг 2 из 4</b>\n\n"
            f"✅ Услуга: {service['name']}\n\n"
            f"Теперь выберите мастера:",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.set_state(BookingStates.choosing_staff)
    except SubscriptionInactiveError:
        await callback.message.edit_text(
            "😔 <b>Сервис временно недоступен</b>\n\nПопробуйте обратиться чуть позже.",
            parse_mode="HTML"
        )
        await state.clear()


@dp.callback_query(F.data.startswith("staff_"))
async def process_staff_selection(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора сотрудника - показываем дни со свободными слотами"""
    staff_id = int(callback.data.split("_")[1])

    data = await state.get_data()
    staffs_cache = data.get("staffs_cache")
    await state.update_data(staff_id=staff_id, date_page=0)

    # Получаем service_id из состояния
    data = await state.get_data()
    service_id = data.get("service_id")
    if not service_id:
        await callback.message.edit_text(
            friendly_error_text("Не выбрана услуга, начните заново"),
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    try:
        # Получаем дни со свободными слотами, передавая service_id
        free_days = await api_request(
            "GET",
            f"/api/v1/staffs/{staff_id}/free-days/",
            params={"service_id": service_id}
        )
    except SubscriptionInactiveError:
        await callback.message.edit_text(
            "😔 <b>Сервис временно недоступен</b>\n\nПопробуйте обратиться чуть позже.",
            parse_mode="HTML"
        )
        await state.clear()
        return
    except Exception as e:
        await callback.message.edit_text(
            friendly_error_text("Не получилось загрузить свободные дни"),
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    # Проверяем на ошибку
    if isinstance(free_days, dict) and "detail" in free_days:
        await callback.message.edit_text(
            friendly_error_text("Не получилось загрузить свободные дни"),
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    # API может вернуть словарь вместо списка
    if isinstance(free_days, dict):
        free_days = free_days.get("days", []) or list(free_days.values())

    if not free_days or not isinstance(free_days, list):
        await callback.message.edit_text(
            "📭 <b>Нет свободных слотов</b>\n\n"
            "У этого мастера нет свободного времени на ближайший месяц. "
            "Попробуйте выбрать другого мастера.",
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    available_dates = []
    for day in free_days:
        if isinstance(day, dict):
            date_value = day.get("date")
        else:
            date_value = str(day)
        if date_value:
            available_dates.append(date_value)

    # Сохраняем нормализованные доступные даты и навигационное состояние
    now = datetime.now()
    if now.month == 12:
        max_month = 1
        max_year = now.year + 1
    else:
        max_month = now.month + 1
        max_year = now.year

    await state.update_data(
        available_dates=available_dates,
        calendar_month=now.month,
        calendar_year=now.year,
        min_calendar_month=now.month,
        min_calendar_year=now.year,
        max_calendar_month=max_month,
        max_calendar_year=max_year,
    )

    keyboard = await calendar_picker.start_calendar(
        available_dates=available_dates,
        display_year=now.year,
        display_month=now.month,
    )

    data = await state.get_data()
    service_name = data.get("service_name", "")

    await callback.message.edit_text(
        f"📝 <b>Запись на услугу · Шаг 3 из 4</b>\n\n"
        f"✅ Услуга: {service_name}\n\n"
        f"Выберите день для записи.\n"
        f"Серым отмечены дни без свободных мест.",
        reply_markup=keyboard,
        parse_mode="HTML"
    )
    await state.set_state(BookingStates.choosing_date)


@dp.callback_query(F.data == "prev_month")
async def handle_prev_month(callback: CallbackQuery, state: FSMContext):
    """Handle previous month navigation"""
    data = await state.get_data()
    current_month = data.get("calendar_month", datetime.now().month)
    current_year = data.get("calendar_year", datetime.now().year)
    min_month = data.get("min_calendar_month", datetime.now().month)
    min_year = data.get("min_calendar_year", datetime.now().year)
    available_dates = data.get("available_dates", [])

    # Move to previous month
    if current_month == 1:
        current_month = 12
        current_year -= 1
    else:
        current_month -= 1

    # Prevent going before minimum month
    nav_date = datetime(current_year, current_month, 1)
    min_date = datetime(min_year, min_month, 1)
    if nav_date < min_date:
        await callback.answer("Нельзя выбирать даты раньше этого месяца")
        return

    await state.update_data(calendar_month=current_month, calendar_year=current_year)

    keyboard = await calendar_picker.start_calendar(
        available_dates=available_dates,
        display_year=current_year,
        display_month=current_month,
    )
    await callback.message.edit_reply_markup(reply_markup=keyboard)
    await callback.answer()


@dp.callback_query(F.data == "next_month")
async def handle_next_month(callback: CallbackQuery, state: FSMContext):
    """Handle next month navigation"""
    data = await state.get_data()
    current_month = data.get("calendar_month", datetime.now().month)
    current_year = data.get("calendar_year", datetime.now().year)
    min_month = data.get("min_calendar_month", datetime.now().month)
    min_year = data.get("min_calendar_year", datetime.now().year)
    max_month = data.get("max_calendar_month")
    max_year = data.get("max_calendar_year")
    available_dates = data.get("available_dates", [])

    if max_month is None or max_year is None:
        now = datetime.now()
        max_year = now.year
        max_month = now.month + 1 if now.month < 12 else 1
        if max_month == 1:
            max_year += 1

    # Move to next month
    if current_month == 12:
        current_month = 1
        current_year += 1
    else:
        current_month += 1

    # Limit navigation to current month + 1 month ahead
    nav_date = datetime(current_year, current_month, 1)
    max_date = datetime(max_year, max_month, 1)
    if nav_date > max_date:
        await callback.answer("Запись возможна только на 1 месяц вперёд")
        return

    await state.update_data(calendar_month=current_month, calendar_year=current_year)

    keyboard = await calendar_picker.start_calendar(
        available_dates=available_dates,
        display_year=current_year,
        display_month=current_month,
    )
    await callback.message.edit_reply_markup(reply_markup=keyboard)
    await callback.answer()


@dp.callback_query(SimpleCalendarCallback.filter())
async def process_calendar_selection(callback: CallbackQuery, callback_data: SimpleCalendarCallback, state: FSMContext):
    """Обработка выбора даты в календаре"""
    if callback_data.act == DialogCalAct.ignore:
        await callback.answer(cache_time=60)
        return

    if callback_data.act == DialogCalAct.day:
        selected_date = datetime(
            int(callback_data.year),
            int(callback_data.month),
            int(callback_data.day),
        ).strftime("%Y-%m-%d")
        await state.update_data(date=selected_date)

        data = await state.get_data()
        staff_id = data.get("staff_id")
        service_id = data.get("service_id")
        service_name = data.get("service_name", "")
        if not service_id or not staff_id:
            await callback.message.edit_text(
                friendly_error_text("Не выбрана услуга или мастер, начните заново"),
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        try:
            free_slots = await api_request(
                "GET",
                f"/api/v1/staffs/{staff_id}/free-slots/",
                params={"date": selected_date, "service_id": service_id},
            )
        except Exception as e:
            await callback.message.edit_text(
                friendly_error_text("Не получилось загрузить свободное время"),
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        if not free_slots:
            await callback.message.edit_text(
                "📭 <b>На эту дату нет свободных мест</b>\n\n"
                "Попробуйте выбрать другой день.",
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        if isinstance(free_slots, dict) and "detail" in free_slots:
            await callback.message.edit_text(
                friendly_error_text("Не получилось загрузить свободное время"),
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        times = []
        time_values = []  # Store ISO datetime values
        for slot in free_slots:
            slot_value = None
            if isinstance(slot, dict):
                if slot.get("status") == "busy":
                    continue
                slot_value = slot.get("start_time") or slot.get("time") or slot.get("slot")
            else:
                slot_value = slot

            if not slot_value:
                continue

            dt = None
            try:
                dt = datetime.fromisoformat(str(slot_value))
            except Exception:
                continue

            local_dt = utc_to_local(dt)
            times.append(local_dt.strftime("%H:%M"))
            time_values.append(str(slot_value))  # Store original ISO value

        if not times:
            await callback.message.edit_text(
                "📭 <b>На эту дату нет свободных мест</b>\n\nПопробуйте выбрать другой день.",
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        await state.update_data(available_times=times, available_slots=time_values)
        keyboard = await timesheet_picker.start_timesheet(available_times=times)

        date_obj = datetime.strptime(selected_date, "%Y-%m-%d")
        date_human = date_obj.strftime("%d.%m.%Y")

        await callback.message.edit_text(
            f"📝 <b>Запись на услугу · Шаг 4 из 4</b>\n\n"
            f"✅ Услуга: {service_name}\n"
            f"✅ Дата: {date_human}\n\n"
            f"Выберите удобное время:",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.set_state(BookingStates.choosing_time)
        return


@dp.callback_query(F.data == "cancel_timesheet")
async def handle_timesheet_cancel(callback: CallbackQuery, state: FSMContext):
    """Handle timesheet cancel - go back to calendar"""
    data = await state.get_data()
    available_dates = data.get("available_dates", [])
    display_year = data.get("calendar_year", datetime.now().year)
    display_month = data.get("calendar_month", datetime.now().month)
    service_name = data.get("service_name", "")

    keyboard = await calendar_picker.start_calendar(
        available_dates=available_dates,
        display_year=display_year,
        display_month=display_month,
    )
    await callback.message.edit_text(
        f"📝 <b>Запись на услугу · Шаг 3 из 4</b>\n\n"
        f"✅ Услуга: {service_name}\n\n"
        f"Выберите день для записи.\n"
        f"Серым отмечены дни без свободных мест.",
        reply_markup=keyboard,
        parse_mode="HTML"
    )
    await state.set_state(BookingStates.choosing_date)
    await callback.answer()


@dp.callback_query(F.data.startswith("time_slot_"))
async def process_timesheet_selection(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора времени"""
    await callback.answer()

    try:
        slot_idx = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        await callback.message.edit_text(
            friendly_error_text("Не получилось определить выбранное время"),
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    data = await state.get_data()
    available_times = data.get("available_times", [])
    available_slots = data.get("available_slots", [])
    duration_minutes = data.get("duration_minutes", 60)
    service_name = data.get("service_name", "")

    if slot_idx >= len(available_slots):
        await callback.message.edit_text(
            friendly_error_text("Это время больше недоступно"),
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    start_time_str = available_slots[slot_idx]

    try:
        start_time = datetime.fromisoformat(str(start_time_str))
    except Exception as e:
        await callback.message.edit_text(
            friendly_error_text("Не получилось обработать выбранное время"),
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    end_time = start_time + timedelta(minutes=duration_minutes)

    await state.update_data(
        start_time=start_time.isoformat(),
        end_time=end_time.isoformat(),
    )

    await callback.message.edit_text(
        f"✏️ <b>Остался последний шаг</b>\n\n"
        f"Как вас записать? Введите ваше имя:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")]]
        ),
        parse_mode="HTML"
    )
    await state.set_state(BookingStates.entering_name)
    return


@dp.message(BookingStates.entering_name)
async def process_name_entry(message: Message, state: FSMContext):
    """Обработка ввода имени клиента после выбора времени"""
    client_name = message.text.strip()
    if not client_name:
        await message.answer("Пожалуйста, введите ваше имя для записи.")
        return

    # Сохраняем имя и переходим к запросу телефона
    await state.update_data(client_name=client_name)
    safe_client_name = html.escape(client_name)

    await message.answer(
        f"📞 <b>Спасибо, {safe_client_name}!</b>\n\n"
        f"Теперь введите номер телефона для связи:\n"
        f"Например: +79991234567",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")]]),
        parse_mode="HTML"
    )
    await state.set_state(BookingStates.entering_phone)


@dp.message(BookingStates.entering_phone)
async def process_phone_entry(message: Message, state: FSMContext):
    """Обработка ввода номера телефона и создание записи"""
    phone = message.text.strip()

    # Простая валидация номера телефона
    if not phone or len(phone) < 10:
        await message.answer("Похоже, номер указан неверно. Попробуйте ещё раз, например: +79991234567")
        return

    data = await state.get_data()
    client_name = data.get("client_name")
    start_time = data.get("start_time")
    end_time = data.get("end_time")
    service_id = data.get("service_id")
    staff_id = data.get("staff_id")

    if not start_time or not end_time or not service_id or not staff_id or not client_name:
        await message.answer(
            friendly_error_text("Не удалось восстановить данные записи, начните заново"),
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    try:
        client_response = await api_request(
            "POST",
            "/api/v1/clients/get-or-create/",
            params={"tg_id": message.from_user.id, "client_name": client_name, "phone": phone}
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного и попробуйте снова.")
        else:
            await message.answer(friendly_error_text("Не получилось сохранить ваши данные"), parse_mode="HTML")
        await state.clear()
        return

    client_id = None
    if isinstance(client_response, dict):
        client_data = client_response.get("client")
        if isinstance(client_data, dict):
            client_id = client_data.get("id")

    if not client_id:
        await message.answer(
            friendly_error_text("Не получилось определить ваш профиль, попробуйте ещё раз"),
            parse_mode="HTML"
        )
        await state.clear()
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
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного и попробуйте снова.")
        elif "APPOINTMENT_LIMIT_REACHED" in str(e):
            await message.answer(
                "📌 <b>Достигнут лимит активных записей</b>\n\n"
                "Дождитесь завершения текущей записи или отмените одну из них "
                "в разделе «Мои записи».",
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
        else:
            await message.answer(friendly_error_text("Не получилось создать запись"), parse_mode="HTML")
        await state.clear()
        return

    start_dt = datetime.fromisoformat(start_time)
    end_dt = datetime.fromisoformat(end_time)

    # Конвертируем в локальное время для отображения
    start_local = utc_to_local(start_dt)
    end_local = utc_to_local(end_dt)

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Главное меню", callback_data="back_to_main")]
    ])

    await message.answer(
        f"✅ <b>Готово! Вы записаны</b>\n\n"
        f"✂️ Услуга: {result['service']['name']}\n"
        f"👤 Мастер: {result['staff']['name']}\n"
        f"💰 Стоимость: {result['service']['price']}₽\n"
        f"📅 Дата: {start_local.strftime('%d.%m.%Y')}\n"
        f"⏰ Время: {start_local.strftime('%H:%M')}–{end_local.strftime('%H:%M')}\n\n"
        f"Ждём вас! Если планы изменятся — отменить запись можно "
        f"в разделе «Мои записи».",
        reply_markup=keyboard,
        parse_mode="HTML"
    )

    await state.clear()


@dp.message(Command("my_appointments"))
async def cmd_my_appointments(message: Message):
    """Показать записи клиента"""
    try:
        client_data = await get_client_profile(message.from_user.id, message.from_user.first_name)
        client_id = client_data["client"]["id"]

        appointments = await api_request("GET", f"/api/v1/clients/{client_id}/appointments/")

        if not appointments:
            await message.answer(
                "🗒 <b>У вас пока нет записей</b>\n\n"
                "Когда запишетесь на услугу, она появится здесь.",
                reply_markup=get_back_to_menu_keyboard(),
                parse_mode="HTML"
            )
            return

        # Формируем сообщение со списком записей
        text = "📋 <b>Ваши записи</b>\n\n"
        buttons = []

        for appointment in appointments:
            start_time = datetime.fromisoformat(appointment["start_time"])
            start_time_local = utc_to_local(start_time)
            date_str = start_time_local.strftime("%d.%m.%Y")
            time_str = start_time_local.strftime("%H:%M")

            text += (
                f"📅 <b>{date_str} в {time_str}</b>\n"
                f"✂️ {appointment['service']['name']}\n"
                f"👤 Мастер: {appointment['staff']['name']}\n"
                f"💰 {appointment['service']['price']}₽\n\n"
            )

            buttons.append([InlineKeyboardButton(
                text=f"❌ Отменить запись {date_str} в {time_str}",
                callback_data=f"cancel_appointment_{appointment['id']}"
            )])

        buttons.append([InlineKeyboardButton(text="◀️ Главное меню", callback_data="back_to_main")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного.")
        else:
            await message.answer(friendly_error_text("Не получилось загрузить записи"), parse_mode="HTML")


@dp.callback_query(F.data.startswith("cancel_appointment_"))
async def process_cancel_appointment(callback: CallbackQuery):
    """Запрос подтверждения отмены записи"""
    appointment_id = int(callback.data.split("_")[2])
    await callback.answer()

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Да, отменить запись", callback_data=f"confirm_cancel_{appointment_id}")],
        [InlineKeyboardButton(text="↩️ Не отменять", callback_data="my_appointments")],
    ])

    await callback.message.edit_text(
        "⚠️ <b>Отменить запись?</b>\n\n"
        "Это действие нельзя будет вернуть. Если передумаете — "
        "придётся записываться заново.",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("confirm_cancel_"))
async def process_confirm_cancel_appointment(callback: CallbackQuery):
    """Подтверждённая отмена существующей записи"""
    appointment_id = int(callback.data.split("_")[2])

    # Получаем client_id
    client_data = await get_client_profile(callback.from_user.id, callback.from_user.first_name)
    client_id = client_data["client"]["id"] if client_data and "client" in client_data else None

    if not client_id:
        await callback.message.edit_text(
            friendly_error_text("Не удалось определить ваш профиль"),
            reply_markup=get_back_to_menu_keyboard(),
            parse_mode="HTML"
        )
        return

    try:
        await api_request("POST", f"/api/v1/clients/{client_id}/appointments/{appointment_id}/")

        await callback.answer("Запись отменена")
        await callback.message.edit_text(
            "✅ <b>Запись отменена</b>\n\n"
            "Будем рады видеть вас снова!",
            reply_markup=get_client_main_menu(),
            parse_mode="HTML"
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного и попробуйте снова.")
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось отменить запись"), parse_mode="HTML")