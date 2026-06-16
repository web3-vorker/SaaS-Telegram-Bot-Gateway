# Клиентские хендлеры - команды для обычных пользователей

from datetime import datetime, timedelta
import calendar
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
                text=f"   {MONTHS_RU[display_month - 1]} {display_year}   ",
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
                                text="Занято",
                                callback_data=self.ignore_callback
                            )
                        )
            kb.append(week_row)
        
        # Navigation buttons (Previous and Next month)
        nav_row = [
            InlineKeyboardButton(text="◀", callback_data=self.prev_month_callback),
            InlineKeyboardButton(text="▶", callback_data=self.next_month_callback),
        ]
        kb.append(nav_row)
        
        # Back button
        kb.append([InlineKeyboardButton(text="◀️ Назад", callback_data=self.cancel_callback)])
        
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
            f"👋 <b>Добро пожаловать, {message.from_user.first_name}!</b>\n\n"
            "Я помогу вам записаться на услуги.\n"
            "Выберите действие:",
            reply_markup=get_client_main_menu(),
            parse_mode="HTML"
        )
    except SubscriptionInactiveError:
        await message.answer("😔 Извините, бот временно не доступен.")
        return


@dp.callback_query(F.data == "book_service")
async def callback_book_service(callback: CallbackQuery, state: FSMContext):
    """Начало процесса записи через callback"""
    await callback.answer()
    try:
        # Получаем список услуг
        services = await api_request("GET", "/api/v1/services/")
    
        if not services:
            await callback.message.edit_text("К сожалению, услуги пока недоступны.")
            return
        
        # Создаем клавиатуру с услугами
        buttons = []
        for service in services:
            buttons.append([InlineKeyboardButton(
                text=f"{service['name']} - {service['price']}₽ ({service['duration_minutes']}мин)",
                callback_data=f"service_{service['id']}"
            )])
        
        # Добавляем кнопку отмены
        buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")])
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text("Выберите услугу:", reply_markup=keyboard)
        await state.set_state(BookingStates.choosing_service)
    except SubscriptionInactiveError:
        await callback.message.edit_text("😔 Извините, бот временно не доступен.")
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Пожалуйста, подождите немного и попробуйте снова.")
        else:
            await callback.message.edit_text(f"❌ Ошибка при получении услуг: {str(e)}")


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
                "У вас пока нет записей.",
                reply_markup=get_back_to_menu_keyboard()
            )
            return
        
        # Формируем сообщение со списком записей
        text = "📋 <b>Ваши записи:</b>\n\n"
        buttons = []
        
        for appointment in appointments:
            start_time = datetime.fromisoformat(appointment["start_time"])
            start_time_local = utc_to_local(start_time)
            date_str = start_time_local.strftime("%d.%m.%Y")
            time_str = start_time_local.strftime("%H:%M")
            
            text += (
                f"📅 <b>{date_str}</b> в <b>{time_str}</b>\n"
                f"✂️ {appointment['service']['name']}\n"
                f"👤 Мастер: {appointment['staff']['name']}\n"
                f"💰 {appointment['service']['price']}₽\n\n"
            )
            
            buttons.append([InlineKeyboardButton(
                text=f"❌ Отменить запись на {date_str} {time_str}",
                callback_data=f"cancel_appointment_{appointment['id']}"
            )])
        
        buttons.append([InlineKeyboardButton(text="◀️ Главное меню", callback_data="back_to_main")])
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
    except SubscriptionInactiveError:
        await callback.message.edit_text("😔 Извините, бот временно не доступен.")
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Пожалуйста, подождите немного.")
        else:
            await callback.message.edit_text(f"❌ Ошибка: {str(e)}")


@dp.callback_query(F.data == "back_to_main")
async def callback_back_to_main(callback: CallbackQuery, state: FSMContext):
    """Вернуться в главное меню"""
    await state.clear()
    await callback.answer()
    
    from bot.keyboards.client import get_client_main_menu
    
    await callback.message.edit_text(
        f"👋 <b>Добро пожаловать, {callback.from_user.first_name}!</b>\n\n"
        "Я помогу вам записаться на услуги.\n"
        "Выберите действие:",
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
            await message.answer("К сожалению, услуги пока недоступны.")
            return
        
        # Создаем клавиатуру с услугами
        buttons = []
        for service in services:
            buttons.append([InlineKeyboardButton(
                text=f"{service['name']} - {service['price']}₽ ({service['duration_minutes']}мин)",
                callback_data=f"service_{service['id']}"
            )])
        
        # Добавляем кнопку отмены
        buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")])
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await message.answer("Выберите услугу:", reply_markup=keyboard)
        await state.set_state(BookingStates.choosing_service)
    except SubscriptionInactiveError:
        await message.answer("😔 Извините, бот временно не доступен.")
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Пожалуйста, подождите немного и попробуйте снова.")
        else:
            await message.answer(f"❌ Ошибка при получении услуг: {str(e)}")


@dp.callback_query(F.data == "cancel")
async def callback_cancel(callback: CallbackQuery, state: FSMContext):
    """Отмена действия и возврат в главное меню"""
    await state.clear()
    await callback.answer("Отменено")
    
    from bot.keyboards.client import get_client_main_menu
    
    await callback.message.edit_text(
        f"👋 <b>Добро пожаловать, {callback.from_user.first_name}!</b>\n\n"
        "Я помогу вам записаться на услуги.\n"
        "Выберите действие:",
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
            await callback.message.answer("Услуга не найдена.")
            return
        
        duration_minutes = service["duration_minutes"]
        await state.update_data(service_id=service_id, duration_minutes=duration_minutes)
        
        # Получаем список мастеров ДЛЯ ЭТОЙ УСЛУГИ
        staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")
        
        if not staffs:
            await callback.message.answer("К сожалению, мастеров для этой услуги пока нет.")
            await state.clear()
            return
        
        # Создаем клавиатуру с мастерами
        buttons = []
        for staff in staffs:
            buttons.append([InlineKeyboardButton(
                text=f"{staff['name']} - {staff['role']}",
                callback_data=f"staff_{staff['id']}"
            )])
        
        # Добавляем кнопку отмены
        buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")])
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text("Выберите мастера:", reply_markup=keyboard)
        await state.set_state(BookingStates.choosing_staff)
    except SubscriptionInactiveError:
        await callback.message.edit_text("😔 Извините, бот временно не доступен.")
        await state.clear()


@dp.callback_query(F.data.startswith("staff_"))
async def process_staff_selection(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора сотрудника - показываем дни со свободными слотами"""
    staff_id = int(callback.data.split("_")[1])
    await state.update_data(staff_id=staff_id, date_page=0)
    
    # Получаем service_id из состояния
    data = await state.get_data()
    service_id = data.get("service_id")
    if not service_id:
        await callback.message.answer("Ошибка: не выбрана услуга.")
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
        await callback.message.edit_text("😔 Извините, бот временно не доступен.")
        await state.clear()
        return
    except Exception as e:
        await callback.message.answer(f"Ошибка при получении дней: {str(e)}")
        await state.clear()
        return
    
    # Проверяем на ошибку
    if isinstance(free_days, dict) and "detail" in free_days:
        await callback.message.answer(f"Ошибка: {free_days['detail']}")
        await state.clear()
        return
    
    # API может вернуть словарь вместо списка
    if isinstance(free_days, dict):
        free_days = free_days.get("days", []) or list(free_days.values())
    
    if not free_days or not isinstance(free_days, list):
        await callback.message.edit_text("К сожалению, на ближайший месяц нет свободных слотов.")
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

    await callback.message.edit_text(
        "Выберите день для записи:",
        reply_markup=keyboard,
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
        await callback.answer("Запись возможна только на 1 месяц вперед")
        return
    
    await state.update_data(calendar_month=current_month, calendar_year=current_year)
    
    keyboard = await calendar_picker.start_calendar(
        available_dates=available_dates,
        display_year=current_year,
        display_month=current_month,
    )
    await callback.message.edit_reply_markup(reply_markup=keyboard)
    await callback.answer()


@dp.callback_query(F.data == "cancel")
async def handle_calendar_cancel(callback: CallbackQuery, state: FSMContext):
    """Handle calendar cancel"""
    await callback.message.edit_text(
        "Выбор даты отменён.",
        reply_markup=get_client_main_menu(),
    )
    await state.clear()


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
        if not service_id or not staff_id:
            await callback.message.edit_text("Ошибка: не выбрана услуга или мастер.")
            await state.clear()
            return

        try:
            free_slots = await api_request(
                "GET",
                f"/api/v1/staffs/{staff_id}/free-slots/",
                params={"date": selected_date, "service_id": service_id},
            )
        except Exception as e:
            await callback.message.edit_text(f"Ошибка при получении слотов: {str(e)}")
            await state.clear()
            return

        if not free_slots:
            await callback.message.edit_text("К сожалению, на эту дату нет свободных слотов.")
            await state.clear()
            return

        if isinstance(free_slots, dict) and "detail" in free_slots:
            await callback.message.edit_text(f"Ошибка: {free_slots['detail']}")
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
            await callback.message.edit_text("К сожалению, на эту дату нет свободных слотов.")
            await state.clear()
            return

        await state.update_data(available_times=times, available_slots=time_values)
        keyboard = await timesheet_picker.start_timesheet(available_times=times)
        await callback.message.edit_text("Выберите время:", reply_markup=keyboard)
        await state.set_state(BookingStates.choosing_time)
        return


@dp.callback_query(F.data == "cancel_timesheet")
async def handle_timesheet_cancel(callback: CallbackQuery, state: FSMContext):
    """Handle timesheet cancel - go back to calendar"""
    data = await state.get_data()
    available_dates = data.get("available_dates", [])
    display_year = data.get("calendar_year", datetime.now().year)
    display_month = data.get("calendar_month", datetime.now().month)
    
    keyboard = await calendar_picker.start_calendar(
        available_dates=available_dates,
        display_year=display_year,
        display_month=display_month,
    )
    await callback.message.edit_text(
        "Выберите день для записи:",
        reply_markup=keyboard,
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
        await callback.message.edit_text("Ошибка при выборе времени.")
        await state.clear()
        return

    data = await state.get_data()
    available_times = data.get("available_times", [])
    available_slots = data.get("available_slots", [])
    duration_minutes = data.get("duration_minutes", 60)

    if slot_idx >= len(available_slots):
        await callback.message.edit_text("Ошибка: неверный индекс времени.")
        await state.clear()
        return

    start_time_str = available_slots[slot_idx]

    try:
        start_time = datetime.fromisoformat(str(start_time_str))
    except Exception as e:
        await callback.message.edit_text(f"Ошибка при выборе времени: {str(e)}")
        await state.clear()
        return

    end_time = start_time + timedelta(minutes=duration_minutes)

    await state.update_data(
        start_time=start_time.isoformat(),
        end_time=end_time.isoformat(),
    )

    await callback.message.edit_text(
        "Введите ваше имя для записи:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")]]
        ),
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
    
    await message.answer(
        "Введите ваш номер телефона для связи:\n\n"
        "Например: +79991234567 или 89991234567",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")]])
    )
    await state.set_state(BookingStates.entering_phone)


@dp.message(BookingStates.entering_phone)
async def process_phone_entry(message: Message, state: FSMContext):
    """Обработка ввода номера телефона и создание записи"""
    phone = message.text.strip()
    
    # Простая валидация номера телефона
    if not phone or len(phone) < 10:
        await message.answer("Пожалуйста, введите корректный номер телефона.")
        return
    
    data = await state.get_data()
    client_name = data.get("client_name")
    start_time = data.get("start_time")
    end_time = data.get("end_time")
    service_id = data.get("service_id")
    staff_id = data.get("staff_id")

    if not start_time or not end_time or not service_id or not staff_id or not client_name:
        await message.answer("Ошибка: не удалось восстановить данные записи. Попробуйте начать заново.")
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
            await message.answer("⏳ Слишком много запросов. Пожалуйста, подождите немного и попробуйте снова.")
        else:
            await message.answer(f"❌ Ошибка при создании профиля клиента: {str(e)}")
        await state.clear()
        return

    client_id = None
    if isinstance(client_response, dict):
        client_data = client_response.get("client")
        if isinstance(client_data, dict):
            client_id = client_data.get("id")

    if not client_id:
        await message.answer("❌ Не удалось получить id клиента. Попробуйте ещё раз.")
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
            await message.answer("⏳ Слишком много запросов. Пожалуйста, подождите немного и попробуйте снова.")
        else:
            await message.answer(f"❌ Ошибка при создании записи: {str(e)}")
        await state.clear()
        return

    start_dt = datetime.fromisoformat(start_time)
    end_dt = datetime.fromisoformat(end_time)
    
    # Конвертируем в локальное время для отображения
    start_local = utc_to_local(start_dt)
    end_local = utc_to_local(end_dt)

    from bot.keyboards.client import get_client_main_menu
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Главное меню", callback_data="back_to_main")]
    ])

    await message.answer(
        f"✅ <b>Запись успешно создана!</b>\n\n"
        f"✂️ Услуга: {result['service']['name']}\n"
        f"👤 Мастер: {result['staff']['name']}\n"
        f"💰 Стоимость: {result['service']['price']}₽\n"
        f"📅 Дата: {start_local.strftime('%d.%m.%Y')}\n"
        f"⏰ Время: {start_local.strftime('%H:%M')} - {end_local.strftime('%H:%M')}",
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
            from bot.keyboards.client import get_client_main_menu
            await message.answer(
                "У вас пока нет записей.",
                reply_markup=get_back_to_menu_keyboard()
            )
            return
        
        # Формируем сообщение со списком записей
        text = "📋 <b>Ваши записи:</b>\n\n"
        buttons = []
        
        for appointment in appointments:
            start_time = datetime.fromisoformat(appointment["start_time"])
            start_time_local = utc_to_local(start_time)
            date_str = start_time_local.strftime("%d.%m.%Y")
            time_str = start_time_local.strftime("%H:%M")
            
            text += (
                f"📅 <b>{date_str}</b> в <b>{time_str}</b>\n"
                f"✂️ {appointment['service']['name']}\n"
                f"👤 Мастер: {appointment['staff']['name']}\n"
                f"💰 {appointment['service']['price']}₽\n\n"
            )
            
            buttons.append([InlineKeyboardButton(
                text=f"❌ Отменить запись на {date_str} {time_str}",
                callback_data=f"cancel_appointment_{appointment['id']}"
            )])
        
        from bot.keyboards.client import get_client_main_menu
        buttons.append([InlineKeyboardButton(text="◀️ Главное меню", callback_data="back_to_main")])
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Пожалуйста, подождите немного.")
        else:
            await message.answer(f"❌ Ошибка: {str(e)}")


@dp.callback_query(F.data.startswith("cancel_appointment_"))
async def process_cancel_appointment(callback: CallbackQuery):
    """Обработка отмены существующей записи"""
    appointment_id = int(callback.data.split("_")[2])
    
    # Получаем client_id
    client_data = await get_client_profile(callback.from_user.id, callback.from_user.first_name)
    client_id = client_data["client"]["id"] if client_data and "client" in client_data else None
    
    if not client_id:
        await callback.message.edit_text("❌ Не удалось получить информацию о клиенте.")
        return
    
    try:
        await api_request("POST", f"/api/v1/clients/{client_id}/appointments/{appointment_id}/")
        
        await callback.answer("✅ Запись отменена")
        await callback.message.edit_text(
            "✅ <b>Запись успешно отменена!</b>\n\n"
            "Выберите действие:",
            reply_markup=get_client_main_menu(),
            parse_mode="HTML"
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Пожалуйста, подождите немного и попробуйте снова.")
        else:
            await callback.message.edit_text(f"❌ Ошибка при отмене записи: {str(e)}")