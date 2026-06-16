# Админ хендлеры - управление записями и админ-панель

from datetime import datetime, timedelta
from aiogram import F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from bot.init_bot import dp
from bot.states import BookingStates, AdminStates
from bot.utils import api_request, get_client_profile, utc_to_local
from bot.utils.api import SubscriptionInactiveError
from bot.utils.context import current_api_key
from bot.keyboards.admin import get_admin_main_keyboard, get_admin_back_keyboard, get_renew_subscription
from bot.config.config import bot_config


async def send_admin_panel(message: Message, edit: bool = False):
    """Отправить админ-панель"""
    try:
        # Проверяем статус подписки через любой админский endpoint
        await api_request("GET", "/admin/services/", api_key=current_api_key.get())
        
        keyboard = get_admin_main_keyboard()

        text = (
            "👑 <b>Админ-панель</b>\n\n"
            "Здесь вы можете управлять своим бизнесом:\n"
            "• Просматривать и создавать записи\n"
            "• Добавлять/удалять сотрудников\n"
            "• Добавлять/удалять услуги\n\n"
            "Уведомления о новых и отменённых записях приходят автоматически."
        )

        if edit:
            await message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        else:
            await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
            
    except SubscriptionInactiveError as e:
        # Показываем баннер о неактивной подписке
        admin_username = bot_config.admin_username if hasattr(bot_config, 'admin_username') else "admin"
        business_id = e.business_id if hasattr(e, 'business_id') and e.business_id else "N/A"
        
        text = (
            "⚠️ <b>Ваша подписка закончилась!</b>\n\n"
            "Чтобы восстановить работу бота, продлите подписку.\n\n"
            f"<b>Business ID:</b> <code>{business_id}</code>\n"
            "<i>(Отправьте ваш Business ID администратору для продления подписки)</i>"
        )
        
        keyboard = get_renew_subscription()
        
        if edit:
            await message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        else:
            await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    """Обработчик команды /admin для владельца бизнеса"""
    try:
        client_data = await get_client_profile(message.from_user.id, message.from_user.first_name)
        if not client_data.get("is_owner"):
            await message.answer("❌ Доступно только владельцу бизнеса.")
            return

        await send_admin_panel(message)
    except SubscriptionInactiveError:
        # Обработка уже в send_admin_panel
        await send_admin_panel(message)


@dp.callback_query(F.data == "admin_subscription_info")
async def admin_subscription_info(callback: CallbackQuery):
    """Показать информацию о подписке"""
    await callback.answer()
    
    try:
        subscription_info = await api_request("GET", "/admin/subscription_info/", api_key=current_api_key.get())
        
        subscription_plan = subscription_info.get("subscription_plan", "N/A")
        subscription_expires_text = subscription_info.get("subscription_expires_at")
        days_left = subscription_info.get("subscription_days_left")
        days_left_text = f"{days_left} дн." if days_left is not None else "∞"

        if subscription_plan is None:
            subscription_plan = "Бессрочный"

        text = (
            f"📊 <b>Информация о подписке</b>\n\n"
            f"💼 План: {subscription_plan}\n"
            f"📅 Дата истечения: {subscription_expires_text}\n"
            f"⏳ Осталось дней: {days_left_text}\n"
        )

        await callback.message.edit_text(text, reply_markup=get_admin_back_keyboard(), parse_mode="HTML")
    except SubscriptionInactiveError:
        await send_admin_panel(callback.message, edit=True)

@dp.callback_query(F.data == "admin_all_appointments")
async def admin_all_appointments(callback: CallbackQuery):
    """Показать меню фильтров для записей"""
    await callback.answer()
    
    try:
        # Получаем количество записей по периодам
        all_appointments = await api_request("GET", "/admin/appointments/", api_key=current_api_key.get())
        unmarked_appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
        
        now = datetime.now()
        today = now.date()
        tomorrow = today + timedelta(days=1)
        week_end = today + timedelta(days=7)
        
        today_count = 0
        tomorrow_count = 0
        week_count = 0
        unmarked_count = len(unmarked_appointments)
        
        for apt in all_appointments:
            apt_start = datetime.fromisoformat(apt["start_time"])
            apt_date = apt_start.date()
            
            if apt_date == today:
                today_count += 1
            if apt_date == tomorrow:
                tomorrow_count += 1
            if today <= apt_date <= week_end:
                week_count += 1
        
        text = "📋 <b>Управление записями</b>\n\nВыберите период для просмотра:"
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text=f"📅 Сегодня ({today_count})", callback_data="apt_filter:today"),
                InlineKeyboardButton(text=f"📆 Завтра ({tomorrow_count})", callback_data="apt_filter:tomorrow")
            ],
            [
                InlineKeyboardButton(text=f"📊 Эта неделя ({week_count})", callback_data="apt_filter:week"),
                InlineKeyboardButton(text=f"📋 Все ({len(all_appointments)})", callback_data="apt_filter:all")
            ],
            [
                InlineKeyboardButton(text=f"⏰ Неотмеченные ({unmarked_count})", callback_data="apt_filter:unmarked")
            ],
            [
                InlineKeyboardButton(text="📜 История записей", callback_data="admin_appointment_history")
            ],
            [
                InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")
            ]
        ])
        
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        
    except SubscriptionInactiveError:
        await send_admin_panel(callback.message, edit=True)
    except Exception as e:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
        ])
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=keyboard)
        else:
            await callback.message.edit_text(f"❌ Не удалось получить записи: {str(e)}", reply_markup=keyboard)


@dp.callback_query(F.data == "admin_appointment_history")
async def admin_appointment_history(callback: CallbackQuery, page: int = 0):
    """Показать историю всех записей"""
    await callback.answer()
    
    try:
        # Получаем историю записей
        history = await api_request("GET", "/admin/appointments/history/", api_key=current_api_key.get())
        
        if not history:
            text = "📜 <b>История записей</b>\n\nИстория пуста."
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 К фильтрам", callback_data="admin_all_appointments")]
            ])
            await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
            return
        
        # Пагинация
        items_per_page = 10
        start_idx = page * items_per_page
        end_idx = start_idx + items_per_page
        page_items = history[start_idx:end_idx]
        total_pages = (len(history) + items_per_page - 1) // items_per_page
        
        text = f"📜 <b>История записей ({len(history)}):</b>\n\n"
        
        keyboard_buttons = []
        
        for idx, apt in enumerate(page_items, start_idx + 1):
            start = datetime.fromisoformat(apt["start_time"])
            
            # Конвертируем в локальное время для отображения
            start_local = utc_to_local(start)
            
            # Определяем статус записи
            apt_status = apt.get("status", "scheduled")
            if apt_status == "scheduled":
                status_emoji = "✅"
                status_text = "Запланировано"
            elif apt_status == "completed":
                status_emoji = "✔️"
                status_text = "Выполнено"
            elif apt_status == "no_show":
                status_emoji = "❌"
                status_text = "Не пришел"
            elif apt_status == "cancelled":
                status_emoji = "🚫"
                status_text = "Отменено"
            else:
                status_emoji = "⚠️"
                status_text = apt_status
            
            text += "━━━━━━━━━━━━━━━━━━━━\n"
            text += f"{status_emoji} <b>{start_local.strftime('%d.%m.%Y %H:%M')}</b>\n"
            text += f"👤 {apt['client_name']}\n"
            text += f"💼 {apt['service']['name']}\n"
            text += f"✂️ {apt['staff']['name']}\n"
            text += f"📊 {status_text}\n\n"
        
        text += f"<i>Страница {page + 1} из {total_pages}</i>\n"
        
        # Кнопки пагинации
        pagination_buttons = []
        if page > 0:
            pagination_buttons.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"history_page:{page - 1}"))
        if end_idx < len(history):
            pagination_buttons.append(InlineKeyboardButton(text="Дальше ➡️", callback_data=f"history_page:{page + 1}"))
        
        if pagination_buttons:
            keyboard_buttons.append(pagination_buttons)
        
        keyboard_buttons.append([
            InlineKeyboardButton(text="🔙 К фильтрам", callback_data="admin_all_appointments")
        ])
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
        
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        
    except Exception as e:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 К фильтрам", callback_data="admin_all_appointments")]
        ])
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=keyboard)
        else:
            await callback.message.edit_text(f"❌ Ошибка: {str(e)}", reply_markup=keyboard)


@dp.callback_query(F.data.startswith("history_page:"))
async def history_page_handler(callback: CallbackQuery):
    """Обработчик пагинации истории"""
    page = int(callback.data.split(":")[1])
    await admin_appointment_history(callback, page)


@dp.callback_query(F.data.startswith("apt_filter:"))
async def show_filtered_appointments(callback: CallbackQuery):
    """Показать список записей по выбранному фильтру"""
    await callback.answer()
    
    filter_type = callback.data.split(":")[1]
    
    try:
        all_appointments = await api_request("GET", "/admin/appointments/", api_key=current_api_key.get())
        
        # Для неотмеченных используем отдельный endpoint
        if filter_type == "unmarked":
            all_appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
    except Exception as e:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            get_admin_back_keyboard()
        ])
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=keyboard)
        else:
            await callback.message.edit_text(f"❌ Ошибка: {str(e)}", reply_markup=keyboard)
        return
    
    # Фильтруем записи
    now = datetime.now()
    today = now.date()
    tomorrow = today + timedelta(days=1)
    week_end = today + timedelta(days=7)
    
    filtered = []
    
    if filter_type == "unmarked":
        # Для неотмеченных уже получили отфильтрованные данные с сервера
        filtered = all_appointments
    else:
        # Для остальных фильтров работаем как обычно
        for apt in all_appointments:
            apt_start = datetime.fromisoformat(apt["start_time"])
            apt_date = apt_start.date()
            
            if filter_type == "today" and apt_date == today:
                filtered.append(apt)
            elif filter_type == "tomorrow" and apt_date == tomorrow:
                filtered.append(apt)
            elif filter_type == "week" and today <= apt_date <= week_end:
                filtered.append(apt)
            elif filter_type == "all":
                filtered.append(apt)
    
    if not filtered:
        filter_names = {
            "today": "на сегодня",
            "tomorrow": "на завтра",
            "week": "на эту неделю",
            "all": "всего",
            "unmarked": "неотмеченных"
        }
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 К фильтрам", callback_data="admin_all_appointments")]
        ])
        await callback.message.edit_text(
            f"📋 Нет записей {filter_names[filter_type]}",
            reply_markup=keyboard
        )
        return
    
    # Формируем сообщение
    filter_names = {
        "today": "сегодня",
        "tomorrow": "завтра",
        "week": "на эту неделю",
        "all": "все",
        "unmarked": "неотмеченные"
    }
    
    text = f"📅 <b>Записи {filter_names[filter_type]} ({len(filtered)}):</b>\n\n"
    
    keyboard_buttons = []
    
    for idx, apt in enumerate(filtered, 1):
        start = datetime.fromisoformat(apt["start_time"])
        end = datetime.fromisoformat(apt["end_time"])
        
        # Конвертируем в локальное время для отображения
        start_local = utc_to_local(start)
        end_local = utc_to_local(end)
        
        # Определяем статус записи
        apt_status = apt.get("status", "scheduled")
        if apt_status == "scheduled":
            status = "⏳ Запланировано"
        elif apt_status == "completed":
            status = "✔️ Выполнено"
        elif apt_status == "no_show":
            status = "❌ Не пришел"
        else:
            status = "⚠️ Неизвестный статус"
        
        text += "━━━━━━━━━━━━━━━━━━━━\n"
        text += f"<b>⏰ {start_local.strftime('%d.%m.%Y %H:%M')} - {end_local.strftime('%H:%M')}</b>\n"
        text += f"👤 {apt['client_name']}\n"
        text += f"💼 {apt['service']['name']} ({apt['service']['price']}₽)\n"
        text += f"✂️ Мастер: {apt['staff']['name']}\n"
        text += f"📊 Статус: {status}\n"
        
        # Показываем статус если не scheduled
        if apt_status == "completed":
            text += "📊 Статус: Выполнено\n"
        elif apt_status == "no_show":
            text += "📊 Статус: Не пришел\n"
        elif apt_status == "cancelled":
            text += "📊 Статус: Отменено\n"
        
        text += "\n"
        
        # Для неотмеченных записей всегда показываем кнопки статуса
        if filter_type == "unmarked":
            keyboard_buttons.append([
                InlineKeyboardButton(text=f"✅ Выполнено #{idx}", callback_data=f"admin_status_completed:{apt['id']}"),
                InlineKeyboardButton(text=f"❌ Не пришел #{idx}", callback_data=f"admin_status_no_show:{apt['id']}")
            ])
        elif apt_status == "scheduled":
            # Для будущих записей показываем обычные кнопки
            keyboard_buttons.append([
                InlineKeyboardButton(text=f"❌ Отменить #{idx}", callback_data=f"admin_cancel_apt:{apt['id']}"),
                InlineKeyboardButton(text=f"ℹ️ Детали #{idx}", callback_data=f"admin_apt_details:{apt['id']}")
            ])
        else:
            # Для записей с другими статусами показываем только детали
            keyboard_buttons.append([
                InlineKeyboardButton(text=f"ℹ️ Детали #{idx}", callback_data=f"admin_apt_details:{apt['id']}")
            ])
    
    # Добавляем кнопку "Назад"
    keyboard_buttons.append([
        InlineKeyboardButton(text="🔙 К фильтрам", callback_data="admin_all_appointments")
    ])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
    
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data.startswith("admin_apt_details:"))
async def show_appointment_details(callback: CallbackQuery):
    """Показать детальную информацию о записи"""
    await callback.answer()
    
    appointment_id = int(callback.data.split(":")[1])
    
    try:
        appointments = await api_request("GET", "/admin/appointments/", api_key=current_api_key.get())
        apt = next((a for a in appointments if a["id"] == appointment_id), None)
        
        if not apt:
            await callback.answer("Запись не найдена", show_alert=True)
            return
        
        start = datetime.fromisoformat(apt["start_time"])
        end = datetime.fromisoformat(apt["end_time"])
        
        # Конвертируем в локальное время для отображения
        start_local = utc_to_local(start)
        end_local = utc_to_local(end)
        
        text = (
            f"📝 <b>Детали записи #{apt['id']}</b>\n\n"
            f"📅 Дата: {start_local.strftime('%d.%m.%Y')}\n"
            f"⏰ Время: {start_local.strftime('%H:%M')} - {end_local.strftime('%H:%M')}\n"
            f"👤 Клиент: {apt['client_name']}\n"
            f"📱 Телефон: {apt.get('client_phone', 'Не указан')}\n"
            f"💼 Услуга: {apt['service']['name']}\n"
            f"💰 Цена: {apt['service']['price']}₽\n"
            f"⏱ Длительность: {apt['service']['duration_minutes']} мин\n"
            f"✂️ Мастер: {apt['staff']['name']}\n"
            f"📊 Статус: {apt.get('status', 'scheduled')}"
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отменить запись", callback_data=f"admin_cancel_apt:{appointment_id}")],
            [InlineKeyboardButton(text="🔙 К списку", callback_data="admin_all_appointments")]
        ])
        
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        
    except Exception as e:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            get_admin_back_keyboard()
        ])
        await callback.message.edit_text(f"❌ Ошибка: {str(e)}", reply_markup=keyboard)


@dp.callback_query(F.data.startswith("admin_cancel_apt:"))
async def confirm_cancel_appointment(callback: CallbackQuery):
    """Показать подтверждение отмены записи"""
    await callback.answer()
    
    appointment_id = int(callback.data.split(":")[1])
    
    try:
        appointments = await api_request("GET", "/admin/appointments/", api_key=current_api_key.get())
        apt = next((a for a in appointments if a["id"] == appointment_id), None)
        
        if not apt:
            await callback.answer("Запись не найдена", show_alert=True)
            return
        
        start = datetime.fromisoformat(apt["start_time"])
        end = datetime.fromisoformat(apt["end_time"])
        
        # Конвертируем в локальное время для отображения
        start_local = utc_to_local(start)
        end_local = utc_to_local(end)
        
        text = (
            "⚠️ <b>ПОДТВЕРЖДЕНИЕ ОТМЕНЫ</b>\n\n"
            "Запись будет отменена:\n\n"
            f"📅 Дата: {start_local.strftime('%d.%m.%Y')}\n"
            f"⏰ Время: {start_local.strftime('%H:%M')} - {end_local.strftime('%H:%M')}\n"
            f"👤 Клиент: {apt['client_name']}\n"
            f"💼 Услуга: {apt['service']['name']}\n"
            f"✂️ Мастер: {apt['staff']['name']}\n\n"
            "❗️ Клиент получит уведомление об отмене"
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Да, отменить", callback_data=f"admin_confirm_cancel:{appointment_id}"),
                InlineKeyboardButton(text="❌ Нет", callback_data="admin_all_appointments")
            ]
        ])
        
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        
    except Exception as e:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            get_admin_back_keyboard()
        ])
        await callback.message.edit_text(f"❌ Ошибка: {str(e)}", reply_markup=keyboard)


@dp.callback_query(F.data.startswith("admin_confirm_cancel:"))
async def execute_cancel_appointment(callback: CallbackQuery):
    """Выполнить отмену записи администратором"""
    await callback.answer()
    
    appointment_id = int(callback.data.split(":")[1])
    
    try:
        # Отменяем запись через admin API
        # Backend сам создаст событие и отправит уведомление клиенту через poll_events
        await api_request("POST", f"/admin/appointments/{appointment_id}/cancel/", api_key=current_api_key.get())
        
        text = (
            "✅ <b>Запись отменена</b>\n\n"
            "Клиенту будет отправлено уведомление об отмене"
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="📋 К списку записей", callback_data="admin_all_appointments"),
                InlineKeyboardButton(text="🏠 Главное меню", callback_data="admin_back")
            ]
        ])
        
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        
    except Exception as e:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            get_admin_back_keyboard()
        ])
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=keyboard)
        else:
            await callback.message.edit_text(f"❌ Ошибка при отмене: {str(e)}", reply_markup=keyboard)


@dp.callback_query(F.data == "admin_manage_staffs")
async def admin_manage_staffs(callback: CallbackQuery):
    """Меню управления сотрудниками"""
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/", api_key=current_api_key.get())
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.")
        else:
            await callback.message.edit_text(f"❌ Ошибка: {str(e)}")
        return

    text = "👥 <b>Управление сотрудниками</b>\n\n"
    
    if staffs:
        text += "Ваши сотрудники:\n"
        for staff in staffs:
            text += f"• {staff.get('name')} - {staff.get('role', 'без роли')}\n"
    else:
        text += "У вас пока нет сотрудников.\n"
    
    text += "\nВыберите действие:"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить сотрудника", callback_data="admin_add_staff")],
        [InlineKeyboardButton(text="🔗 Привязать услуги к сотруднику", callback_data="admin_assign_services")] if staffs else [],
        [InlineKeyboardButton(text="🗑 Удалить сотрудника", callback_data="admin_delete_staff")] if staffs else [],
        [InlineKeyboardButton(text="< Назад", callback_data="admin_back")]
    ])
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data == "admin_manage_services")
async def admin_manage_services(callback: CallbackQuery):
    """Меню управления услугами"""
    await callback.answer()
    try:
        services = await api_request("GET", "/admin/services/", api_key=current_api_key.get())
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=keyboard)
        else:
            await callback.message.edit_text(f"❌ Ошибка: {str(e)}")
        return

    text = "🛠️ <b>Управление услугами</b>\n\n"
    
    if services:
        text += "Ваши услуги:\n"
        for service in services:
            text += f"• {service.get('name')} - {service.get('price', '0')}₽, {service.get('duration_minutes', '0')} мин\n"
    else:
        text += "У вас пока нет услуг.\n"
    
    text += "\nВыберите действие:"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить услугу", callback_data="admin_add_service")],
        [InlineKeyboardButton(text="🗑 Удалить услугу", callback_data="admin_delete_service")] if services else [],
        [InlineKeyboardButton(text="< Назад", callback_data="admin_back")]
    ])
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data == "admin_create_appointment")
async def admin_create_appointment_start(callback: CallbackQuery, state: FSMContext):
    """Начало создания записи администратором"""
    await callback.answer()
    
    try:
        # Получаем список услуг
        services = await api_request("GET", "/api/v1/services/", api_key=current_api_key.get())
    
        if not services:
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
            ])
            await callback.message.edit_text(
                "К сожалению, услуги пока недоступны.\nСначала добавьте услуги и сотрудников.",
                reply_markup=keyboard
            )
            return
        
        # Создаем клавиатуру с услугами
        buttons = []
        for service in services:
            buttons.append([InlineKeyboardButton(
                text=f"{service['name']} - {service['price']}₽ ({service['duration_minutes']}мин)",
                callback_data=f"service_{service['id']}"
            )])
        
        # Добавляем кнопку отмены
        buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")])
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text("Выберите услугу:", reply_markup=keyboard)
        await state.set_state(BookingStates.choosing_service)
    except Exception as e:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
        ])
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Пожалуйста, подождите немного и попробуйте снова.", reply_markup=keyboard)
        else:
            await callback.message.edit_text(f"❌ Ошибка при получении услуг: {str(e)}", reply_markup=keyboard)


@dp.callback_query(F.data == "admin_back")
async def admin_back(callback: CallbackQuery):
    """Вернуться в админ-панель"""
    await callback.answer()
    await send_admin_panel(callback.message, edit=True)


@dp.callback_query(F.data.startswith("admin_status_completed:"))
async def mark_appointment_completed(callback: CallbackQuery):
    """Отметить запись как выполненную"""
    await callback.answer()
    
    appointment_id = int(callback.data.split(":")[1])
    
    try:
        # Получаем информацию о записи из неотмеченных
        appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
        apt = next((a for a in appointments if a["id"] == appointment_id), None)
        
        if not apt:
            await callback.answer("Запись не найдена", show_alert=True)
            return
        
        # Обновляем статус через API
        await api_request(
            "POST", 
            f"/admin/appointments/{appointment_id}/update-status/",
            params={"client_id": apt["client_id"], "new_status": "completed"},
            api_key=current_api_key.get()
        )
        
        await callback.answer("✅ Запись отмечена как выполненная", show_alert=True)
        
        # Возвращаемся к списку неотмеченных записей
        # Получаем обновленный список
        unmarked_appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
        
        if not unmarked_appointments:
            text = "📅 <b>Записи неотмеченные (0):</b>\n\nВсе записи отмечены!"
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 К фильтрам", callback_data="admin_all_appointments")]
            ])
            await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        else:
            # Создаем новый callback с нужными данными
            from aiogram.types import CallbackQuery as CQ
            new_callback = CQ(
                id=callback.id,
                from_user=callback.from_user,
                message=callback.message,
                chat_instance=callback.chat_instance,
                data="apt_filter:unmarked"
            )
            await show_filtered_appointments(new_callback)
        
    except Exception as e:
        error_msg = "⏳ Слишком много запросов" if "RATE_LIMIT" in str(e) else "❌ Произошла ошибка"
        await callback.answer(error_msg, show_alert=True)


@dp.callback_query(F.data.startswith("admin_status_no_show:"))
async def mark_appointment_no_show(callback: CallbackQuery):
    """Отметить запись как 'не пришел'"""
    await callback.answer()
    
    appointment_id = int(callback.data.split(":")[1])
    
    try:
        # Получаем информацию о записи из неотмеченных
        appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
        apt = next((a for a in appointments if a["id"] == appointment_id), None)
        
        if not apt:
            await callback.answer("Запись не найдена", show_alert=True)
            return
        
        # Обновляем статус через API
        await api_request(
            "POST", 
            f"/admin/appointments/{appointment_id}/update-status/",
            params={"client_id": apt["client_id"], "new_status": "no_show"},
            api_key=current_api_key.get()
        )
        
        await callback.answer("❌ Запись отмечена как 'не пришел'", show_alert=True)
        
        # Возвращаемся к списку неотмеченных записей
        # Получаем обновленный список
        unmarked_appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
        
        if not unmarked_appointments:
            text = "📅 <b>Записи неотмеченные (0):</b>\n\nВсе записи отмечены!"
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 К фильтрам", callback_data="admin_all_appointments")]
            ])
            await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        else:
            # Создаем новый callback с нужными данными
            from aiogram.types import CallbackQuery as CQ
            new_callback = CQ(
                id=callback.id,
                from_user=callback.from_user,
                message=callback.message,
                chat_instance=callback.chat_instance,
                data="apt_filter:unmarked"
            )
            await show_filtered_appointments(new_callback)
        
    except Exception as e:
        error_msg = "⏳ Слишком много запросов" if "RATE_LIMIT" in str(e) else "❌ Произошла ошибка"
        await callback.answer(error_msg, show_alert=True)


@dp.callback_query(F.data == "admin_manage_schedule")
async def admin_manage_schedule(callback: CallbackQuery):
    """Меню управления графиком работы"""
    await callback.answer()
    
    text = "📅 <b>Управление графиком работы</b>\n\n"
    text += "Здесь вы можете:\n"
    text += "• Добавить выходной день\n"
    text += "• Установить особый график на конкретную дату\n"
    text += "• Просмотреть все исключения\n\n"
    text += "Выберите действие:"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить исключение", callback_data="admin_add_exception")],
        [InlineKeyboardButton(text="📋 Список исключений", callback_data="admin_list_exceptions")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data == "admin_add_exception")
async def admin_add_exception_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления исключения"""
    await callback.answer()
    
    text = (
        "📅 <b>Добавление исключения в график</b>\n\n"
        "Введите дату в формате <code>ДД.ММ.ГГГГ</code>\n"
        "Например: <code>09.05.2026</code>"
    )
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отменить", callback_data="admin_manage_schedule")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
    await state.set_state(AdminStates.waiting_exception_date)


@dp.message(AdminStates.waiting_exception_date)
async def process_exception_date(message: Message, state: FSMContext):
    """Обработка ввода даты для исключения"""
    try:
        from datetime import datetime
        # Парсим дату
        date_obj = datetime.strptime(message.text.strip(), "%d.%m.%Y")
        date_str = date_obj.strftime("%Y-%m-%d")
        
        await state.update_data(exception_date=date_str)
        
        text = (
            f"📅 Дата: <b>{message.text}</b>\n\n"
            "Выберите тип дня:"
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Выходной (не работаем)", callback_data="exception_type_nonworking")],
            [InlineKeyboardButton(text="⏰ Особый график", callback_data="exception_type_custom")],
            [InlineKeyboardButton(text="🔙 Отменить", callback_data="admin_manage_schedule")]
        ])
        
        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
        
    except ValueError:
        await message.answer(
            "❌ Неверный формат даты. Используйте формат <code>ДД.ММ.ГГГГ</code>\n"
            "Например: <code>09.05.2026</code>",
            parse_mode="HTML"
        )


@dp.callback_query(F.data == "exception_type_nonworking")
async def exception_type_nonworking(callback: CallbackQuery, state: FSMContext):
    """Создание выходного дня"""
    await callback.answer()
    
    data = await state.get_data()
    date_str = data.get("exception_date")
    
    if not date_str:
        await callback.message.edit_text("❌ Ошибка: дата не найдена")
        await state.clear()
        return
    
    try:
        # Создаем исключение через API (используем params, не data)
        result = await api_request(
            "POST",
            f"/admin/schedule-exception/?date={date_str}&is_working=false",
            api_key=current_api_key.get()
        )
        
        from datetime import datetime
        date_obj = datetime.strptime(date_str, "%Y-%m-%d")
        
        text = (
            "✅ <b>Выходной день добавлен</b>\n\n"
            f"📅 Дата: {date_obj.strftime('%d.%m.%Y')}\n"
            f"❌ Статус: Не работаем"
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 К списку исключений", callback_data="admin_list_exceptions")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="admin_back")]
        ])
        
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        await state.clear()
        
    except Exception as e:
        await callback.message.edit_text(f"❌ Ошибка при создании исключения: {str(e)}")
        await state.clear()


@dp.callback_query(F.data == "exception_type_custom")
async def exception_type_custom(callback: CallbackQuery, state: FSMContext):
    """Запрос времени начала для особого графика"""
    await callback.answer()
    
    text = (
        "⏰ <b>Особый график работы</b>\n\n"
        "Введите время начала работы в формате <code>ЧЧ:ММ</code>\n"
        "Например: <code>10:00</code>"
    )
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отменить", callback_data="admin_manage_schedule")]
    ])
    
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
    await state.set_state(AdminStates.waiting_custom_start)


@dp.message(AdminStates.waiting_custom_start)
async def process_custom_start_time(message: Message, state: FSMContext):
    """Обработка времени начала"""
    try:
        from datetime import datetime
        # Валидируем время
        time_obj = datetime.strptime(message.text.strip(), "%H:%M")
        
        await state.update_data(custom_start=message.text.strip())
        
        text = (
            f"⏰ Начало: <b>{message.text}</b>\n\n"
            "Введите время окончания работы в формате <code>ЧЧ:ММ</code>\n"
            "Например: <code>16:00</code>"
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отменить", callback_data="admin_manage_schedule")]
        ])
        
        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
        await state.set_state(AdminStates.waiting_custom_end)
        
    except ValueError:
        await message.answer(
            "❌ Неверный формат времени. Используйте формат <code>ЧЧ:ММ</code>\n"
            "Например: <code>10:00</code>",
            parse_mode="HTML"
        )


@dp.message(AdminStates.waiting_custom_end)
async def process_custom_end_time(message: Message, state: FSMContext):
    """Обработка времени окончания и создание исключения"""
    try:
        from datetime import datetime
        # Валидируем время
        time_obj = datetime.strptime(message.text.strip(), "%H:%M")
        
        data = await state.get_data()
        date_str = data.get("exception_date")
        custom_start = data.get("custom_start")
        custom_end = message.text.strip()
        
        if not date_str or not custom_start:
            await message.answer("❌ Ошибка: данные не найдены")
            await state.clear()
            return
        
        # Создаем исключение через API (используем params)
        result = await api_request(
            "POST",
            f"/admin/schedule-exception/?date={date_str}&is_working=true&custom_start={custom_start}&custom_end={custom_end}",
            api_key=current_api_key.get()
        )
        
        date_obj = datetime.strptime(date_str, "%Y-%m-%d")
        
        text = (
            "✅ <b>Особый график добавлен</b>\n\n"
            f"📅 Дата: {date_obj.strftime('%d.%m.%Y')}\n"
            f"⏰ Время работы: {custom_start} - {custom_end}"
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 К списку исключений", callback_data="admin_list_exceptions")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="admin_back")]
        ])
        
        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
        await state.clear()
        
    except ValueError:
        await message.answer(
            "❌ Неверный формат времени. Используйте формат <code>ЧЧ:ММ</code>\n"
            "Например: <code>16:00</code>",
            parse_mode="HTML"
        )
    except Exception as e:
        await message.answer(f"❌ Ошибка при создании исключения: {str(e)}")
        await state.clear()


@dp.callback_query(F.data == "admin_list_exceptions")
async def admin_list_exceptions(callback: CallbackQuery):
    """Показать список всех исключений"""
    await callback.answer()
    
    try:
        exceptions = await api_request("GET", "/admin/schedule-exceptions/", api_key=current_api_key.get())
        
        if not exceptions:
            text = "📋 <b>Исключения в графике</b>\n\nИсключений пока нет."
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="➕ Добавить", callback_data="admin_add_exception")],
                [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_manage_schedule")]
            ])
        else:
            from datetime import datetime
            text = f"📋 <b>Исключения в графике ({len(exceptions)})</b>\n\n"
            
            keyboard_buttons = []
            
            for exc in exceptions:
                date_obj = datetime.strptime(exc["date"], "%Y-%m-%d")
                date_str = date_obj.strftime("%d.%m.%Y")
                
                if exc["is_working"]:
                    status = f"⏰ {exc['custom_start_time']} - {exc['custom_end_time']}"
                else:
                    status = "❌ Выходной"
                
                text += f"📅 {date_str}: {status}\n"
                
                keyboard_buttons.append([
                    InlineKeyboardButton(
                        text=f"🗑 Удалить {date_str}",
                        callback_data=f"delete_exception_{exc['id']}"
                    )
                ])
            
            keyboard_buttons.append([InlineKeyboardButton(text="➕ Добавить", callback_data="admin_add_exception")])
            keyboard_buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_manage_schedule")])
            
            keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
        
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        
    except Exception as e:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_manage_schedule")]
        ])
        await callback.message.edit_text(f"❌ Ошибка: {str(e)}", reply_markup=keyboard)


@dp.callback_query(F.data.startswith("delete_exception_"))
async def delete_exception(callback: CallbackQuery):
    """Удаление исключения"""
    await callback.answer()
    
    exception_id = int(callback.data.split("_")[2])
    
    try:
        await api_request("DELETE", f"/admin/schedule-exception/{exception_id}", api_key=current_api_key.get())
        
        await callback.answer("✅ Исключение удалено", show_alert=True)
        
        # Обновляем список
        await admin_list_exceptions(callback)
        
    except Exception as e:
        await callback.answer(f"❌ Ошибка: {str(e)}", show_alert=True)

