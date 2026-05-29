# Клиентские хендлеры - команды для обычных пользователей

from datetime import datetime, timedelta
from aiogram import F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext


from bot.handlers.admin import send_admin_panel
from bot.init_bot import dp
from bot.keyboards.client import get_client_main_menu, get_back_to_menu_keyboard
from bot.states import BookingStates
from bot.utils import api_request, get_client_profile, utc_to_local, format_time
from bot.utils.api import SubscriptionInactiveError
from bot.utils.context import current_owner_tg_id
from bot.config.config import bot_config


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
    
    # Сохраняем все дни в состоянии
    await state.update_data(all_free_days=free_days)
    
    # Показываем первую страницу
    await show_date_page(callback.message, state, page=0, edit=True)
    await state.set_state(BookingStates.choosing_date)


async def show_date_page(message: Message, state: FSMContext, page: int = 0, edit: bool = False):
    """Показать страницу с датами"""
    data = await state.get_data()
    all_free_days = data.get("all_free_days", [])
    
    if not all_free_days:
        text = "К сожалению, на ближайший месяц нет свободных слотов."
        if edit:
            await message.edit_text(text)
        else:
            await message.answer(text)
        await state.clear()
        return
    
    max_days = 14
    
    # Вычисляем диапазон для текущей страницы
    start_idx = page * max_days
    end_idx = start_idx + max_days
    page_days = all_free_days[start_idx:end_idx]
    
    if not page_days:
        # Если страница пустая, возвращаемся на предыдущую
        if page > 0:
            await show_date_page(message, state, page - 1, edit)
        return
    
    # Создаем клавиатуру с днями
    keyboard_buttons = []
    row = []
    for day in page_days:
        if isinstance(day, dict):
            date_str = day.get("date")
            slots_count = day.get("slots_count", day.get("slots", "?"))
        else:
            date_str = str(day)
            slots_count = "?"
        
        if not date_str:
            continue
        
        try:
            date_obj = datetime.strptime(date_str, "%Y-%m-%d")
        except (ValueError, TypeError):
            continue
        
        day_name = date_obj.strftime("%A")
        day_names_ru = {
            "Monday": "Пн", "Tuesday": "Вт", "Wednesday": "Ср",
            "Thursday": "Чт", "Friday": "Пт", "Saturday": "Сб", "Sunday": "Вс"
        }
        day_name_short = day_names_ru.get(day_name, day_name)
        
        text = f"{date_obj.strftime('%d.%m')} {day_name_short} ({slots_count} сл.)"
        row.append(InlineKeyboardButton(text=text, callback_data=f"date_{date_str}"))
        
        if len(row) == 2:
            keyboard_buttons.append(row)
            row = []
    
    if row:
        keyboard_buttons.append(row)
    
    # Добавляем кнопки навигации
    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"date_page_{page - 1}"))
    
    # Проверяем, есть ли еще дни
    if end_idx < len(all_free_days):
        nav_row.append(InlineKeyboardButton(text="Вперед ➡️", callback_data=f"date_page_{page + 1}"))
    
    if nav_row:
        keyboard_buttons.append(nav_row)
    
    # Добавляем кнопку отмены
    keyboard_buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
    
    # Формируем текст с информацией о странице
    total_days = len(all_free_days)
    showing_from = start_idx + 1
    showing_to = min(end_idx, total_days)
    text = f"Выберите дату (показаны {showing_from}-{showing_to} из {total_days} дней):"
    
    if edit:
        await message.edit_text(text, reply_markup=keyboard)
    else:
        await message.answer(text, reply_markup=keyboard)


@dp.callback_query(F.data.startswith("date_page_"))
async def process_date_page_navigation(callback: CallbackQuery, state: FSMContext):
    """Обработка навигации по страницам дат"""
    await callback.answer()
    page = int(callback.data.split("_")[2])
    await state.update_data(date_page=page)
    await show_date_page(callback.message, state, page, edit=True)


@dp.callback_query(F.data.startswith("date_") & ~F.data.startswith("date_page_"))
async def process_date_selection(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора даты"""
    date_str = callback.data.split("_")[1]
    await state.update_data(date=date_str)
    
    data = await state.get_data()
    staff_id = data["staff_id"]
    service_id = data.get("service_id")
    if not service_id:
        await callback.message.edit_text("Ошибка: не выбрана услуга.")
        await state.clear()
        return
    
    # Получаем свободные слоты с service_id
    try:
        free_slots = await api_request(
            "GET",
            f"/api/v1/staffs/{staff_id}/free-slots/",
            params={"date": date_str, "service_id": service_id}
        )
    except Exception as e:
        await callback.message.edit_text(f"Ошибка при получении слотов: {str(e)}")
        await state.clear()
        return
    
    if not free_slots:
        await callback.message.edit_text("К сожалению, на эту дату нет свободных слотов.")
        await state.clear()
        return
    
    # Создаем клавиатуру со временем
    buttons = []
    for slot in free_slots:
        # slot приходит в ISO формате с UTC, например "2025-05-30T09:00:00"
        dt = datetime.fromisoformat(slot)
        # Конвертируем UTC время в локальное для отображения
        local_dt = utc_to_local(dt)
        buttons.append([InlineKeyboardButton(
            text=local_dt.strftime('%H:%M'),
            callback_data=f"time_{slot}"
        )])
    
    # Добавляем кнопку отмены
    buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text("Выберите время:", reply_markup=keyboard)
    await state.set_state(BookingStates.choosing_time)


@dp.callback_query(F.data.startswith("time_"))
async def process_time_selection(callback: CallbackQuery, state: FSMContext):
    """Обработка выбора времени и создание записи"""
    start_time_str = callback.data.split("time_")[1]
    data = await state.get_data()
    
    # Получаем длительность услуги
    duration_minutes = data.get("duration_minutes", 60)
    
    start_time = datetime.fromisoformat(start_time_str)
    end_time = start_time + timedelta(minutes=duration_minutes)
    
    # Сохраняем время и переходим к вводу имени
    await state.update_data(
        start_time=start_time.isoformat(),
        end_time=end_time.isoformat()
    )

    await callback.message.edit_text(
        "Введите ваше имя для записи:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")]])
    )
    await state.set_state(BookingStates.entering_name)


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