# Админ хендлеры - управление записями и админ-панель

from datetime import datetime, timedelta
import hashlib
import html
from aiogram import F
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from bot.init_bot import dp
from bot.states import BookingStates, AdminStates
from bot.states.admin_booking import AdminBookingStates
from bot.utils import api_request, get_client_profile, utc_to_local
from bot.utils.api import SubscriptionInactiveError
from bot.utils.context import current_api_key
from bot.keyboards.admin import get_admin_main_keyboard, get_admin_back_keyboard, get_renew_subscription
from bot.config.config import bot_config


# Человеческая обёртка для технических ошибок API
def friendly_error_text(prefix: str = "Не получилось выполнить действие") -> str:
    return (
        f"❌ <b>{prefix}</b>\n\n"
        "Похоже, что-то пошло не так. Попробуйте ещё раз через минуту."
    )


def back_keyboard(callback_data: str = "admin_back", text: str = "🔙 Назад") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=text, callback_data=callback_data)]])


STATUS_LABELS = {
    "scheduled": ("⏳", "Запланировано"),
    "completed": ("✅", "Выполнено"),
    "no_show": ("❌", "Клиент не пришёл"),
    "cancelled": ("🚫", "Отменено"),
}


def status_label(status: str) -> tuple[str, str]:
    return STATUS_LABELS.get(status, ("⚠️", status))


async def send_admin_panel(message: Message, edit: bool = False):
    """Отправить админ-панель"""
    try:
        # Проверяем статус подписки через любой админский endpoint
        await api_request("GET", "/admin/services/", api_key=current_api_key.get())

        keyboard = get_admin_main_keyboard()

        text = (
            "👑 <b>Панель управления</b>\n\n"
            "Отсюда можно вести бизнес целиком:\n"
            "• смотреть и создавать записи\n"
            "• управлять сотрудниками и услугами\n"
            "• настраивать график работы\n\n"
            "О новых и отменённых записях бот пришлёт уведомление сам."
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
            "⚠️ <b>Подписка закончилась</b>\n\n"
            "Чтобы бот снова заработал, продлите подписку — "
            "это займёт пару минут.\n\n"
            f"<b>ID вашего бизнеса:</b> <code>{business_id}</code>\n"
            "<i>Отправьте этот ID администратору, чтобы продлить подписку</i>"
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
            await message.answer("❌ Эта команда доступна только владельцу бизнеса.")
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
            f"⭐ <b>Подписка</b>\n\n"
            f"План          {subscription_plan}\n"
            f"Истекает      {subscription_expires_text}\n"
            f"Осталось дней {days_left_text}\n"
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

        text = "📋 <b>Записи</b>\n\nВыберите, что хотите посмотреть:"

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text=f"📅 Сегодня · {today_count}", callback_data="apt_filter:today"),
                InlineKeyboardButton(text=f"📆 Завтра · {tomorrow_count}", callback_data="apt_filter:tomorrow")
            ],
            [
                InlineKeyboardButton(text=f"📊 Неделя · {week_count}", callback_data="apt_filter:week"),
                InlineKeyboardButton(text=f"📋 Все · {len(all_appointments)}", callback_data="apt_filter:all")
            ],
            [
                InlineKeyboardButton(text=f"⏰ Без отметки · {unmarked_count}", callback_data="apt_filter:unmarked")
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
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard())
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить записи"), reply_markup=back_keyboard(), parse_mode="HTML")


@dp.callback_query(F.data == "admin_appointment_history")
async def admin_appointment_history(callback: CallbackQuery, page: int = 0):
    """Показать историю всех записей (компактный список карточек)"""
    try:
        await callback.answer()
    except Exception:
        pass

    try:
        history = await api_request("GET", "/admin/appointments/history/", api_key=current_api_key.get())

        if not history:
            text = "📜 <b>История записей</b>\n\nПока здесь пусто."
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔙 К записям", callback_data="admin_all_appointments")]
            ])
            await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
            return

        await render_appointment_list(
            callback,
            appointments=history,
            title="📜 История записей",
            list_source="history",
            page=page,
        )

    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard("admin_all_appointments", "🔙 К записям"))
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить историю"), reply_markup=back_keyboard("admin_all_appointments", "🔙 К записям"), parse_mode="HTML")


@dp.callback_query(F.data.startswith("history_page:"))
async def history_page_handler(callback: CallbackQuery):
    """Обработчик пагинации истории"""
    page = int(callback.data.split(":")[1])
    await admin_appointment_history(callback, page)


async def render_appointment_list(callback: CallbackQuery, appointments: list, title: str, list_source: str, page: int = 0):
    """
    Компактный список записей: одна строка на запись, без деталей.
    Тап по записи открывает карточку с полной информацией и действиями.
    list_source и page используются для callback_data, чтобы карточка
    знала, куда возвращаться ("Назад к списку").
    """
    items_per_page = 8
    start_idx = page * items_per_page
    end_idx = start_idx + items_per_page
    page_items = appointments[start_idx:end_idx]
    total_pages = max((len(appointments) + items_per_page - 1) // items_per_page, 1)

    text = f"{title} · {len(appointments)}\n\n"
    if total_pages > 1:
        text += f"<i>Страница {page + 1} из {total_pages}</i>\n\n"
    text += "Нажмите на запись, чтобы открыть детали."

    keyboard_buttons = []

    for apt in page_items:
        start = datetime.fromisoformat(apt["start_time"])
        start_local = utc_to_local(start)
        apt_status = apt.get("status", "scheduled")
        emoji, _ = status_label(apt_status)

        button_text = f"{emoji} {start_local.strftime('%d.%m %H:%M')} · {apt['client_name']} · {apt['service']['name']}"
        keyboard_buttons.append([
            InlineKeyboardButton(
                text=button_text,
                callback_data=f"apt_card:{list_source}:{page}:{apt['id']}"
            )
        ])

    pagination_buttons = []
    if page > 0:
        pagination_buttons.append(InlineKeyboardButton(text="⬅️", callback_data=f"{list_source}_page:{page - 1}"))
    if end_idx < len(appointments):
        pagination_buttons.append(InlineKeyboardButton(text="➡️", callback_data=f"{list_source}_page:{page + 1}"))
    if pagination_buttons:
        keyboard_buttons.append(pagination_buttons)

    keyboard_buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_all_appointments")])

    keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data.startswith("apt_filter:"))
async def show_filtered_appointments(callback: CallbackQuery, page: int = 0, filter_type: str = None):
    """Показать компактный список записей по выбранному фильтру"""
    try:
        await callback.answer()
    except Exception:
        # callback уже мог быть отвечен раньше (например, при вызове после
        # смены статуса записи через show_alert=True) — это не ошибка.
        pass

    # filter_type передаётся явным параметром при вызове из других хендлеров
    # (например, после смены статуса записи). Если не передан — берём из callback_data,
    # как при обычном нажатии на кнопку фильтра.
    if filter_type is None:
        filter_type = callback.data.split(":")[1]

    try:
        all_appointments = await api_request("GET", "/admin/appointments/", api_key=current_api_key.get())

        # Для неотмеченных используем отдельный endpoint
        if filter_type == "unmarked":
            all_appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard("admin_all_appointments", "🔙 К записям"))
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить записи"), reply_markup=back_keyboard("admin_all_appointments", "🔙 К записям"), parse_mode="HTML")
        return

    # Фильтруем записи
    now = datetime.now()
    today = now.date()
    tomorrow = today + timedelta(days=1)
    week_end = today + timedelta(days=7)

    filtered = []

    if filter_type == "unmarked":
        filtered = all_appointments
    else:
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

    filter_titles = {
        "today": "📅 Записи на сегодня",
        "tomorrow": "📆 Записи на завтра",
        "week": "📊 Записи на неделю",
        "all": "📋 Все записи",
        "unmarked": "⏰ Записи без отметки"
    }

    if not filtered:
        await callback.message.edit_text(
            f"{filter_titles[filter_type]}\n\nЗдесь пока пусто.",
            reply_markup=back_keyboard("admin_all_appointments", "🔙 К записям"),
            parse_mode="HTML"
        )
        return

    await render_appointment_list(
        callback,
        appointments=filtered,
        title=filter_titles[filter_type],
        list_source=f"filter_{filter_type}",
        page=page,
    )


@dp.callback_query(F.data.regexp(r"^filter_\w+_page:\d+$"))
async def filter_page_handler(callback: CallbackQuery):
    """Пагинация для отфильтрованных списков"""
    source, page_str = callback.data.rsplit(":", 1)
    filter_type = source.replace("filter_", "")
    page = int(page_str)
    await show_filtered_appointments(callback, page=page, filter_type=filter_type)


@dp.callback_query(F.data.startswith("apt_card:"))
async def show_appointment_card(callback: CallbackQuery):
    """
    Карточка одной записи: полные детали + действия.
    callback_data формат: apt_card:{list_source}:{page}:{appointment_id}
    """
    await callback.answer()

    _, list_source, page_str, appointment_id_str = callback.data.split(":")
    appointment_id = int(appointment_id_str)

    try:
        # Неотмеченные записи лежат в отдельном эндпоинте
        endpoint = "/admin/appointments/unmarked/" if list_source == "filter_unmarked" else "/admin/appointments/"
        if list_source == "history":
            endpoint = "/admin/appointments/history/"

        appointments = await api_request("GET", endpoint, api_key=current_api_key.get())
        apt = next((a for a in appointments if a["id"] == appointment_id), None)

        if not apt:
            await callback.answer("Эта запись больше недоступна", show_alert=True)
            return

        start = datetime.fromisoformat(apt["start_time"])
        end = datetime.fromisoformat(apt["end_time"])
        start_local = utc_to_local(start)
        end_local = utc_to_local(end)

        apt_status = apt.get("status", "scheduled")
        emoji, status_text = status_label(apt_status)

        text = (
            f"{emoji} <b>Запись на {start_local.strftime('%d.%m.%Y')}</b>\n\n"
            f"⏰ Время       {start_local.strftime('%H:%M')}–{end_local.strftime('%H:%M')}\n"
            f"👤 Клиент      {apt['client_name']}\n"
            f"📱 Телефон     {apt.get('client_phone', 'не указан')}\n"
            f"✂️ Услуга      {apt['service']['name']}\n"
            f"💰 Стоимость   {apt['service']['price']}₽\n"
            f"💼 Мастер      {apt['staff']['name']}\n"
            f"📊 Статус      {status_text}"
        )

        action_rows = []
        if list_source == "filter_unmarked":
            action_rows.append([
                InlineKeyboardButton(text="✅ Выполнено", callback_data=f"admin_status_completed:{appointment_id}:{list_source}:{page_str}"),
                InlineKeyboardButton(text="❌ Не пришёл", callback_data=f"admin_status_no_show:{appointment_id}:{list_source}:{page_str}"),
            ])
        elif apt_status == "scheduled" and list_source != "history":
            action_rows.append([
                InlineKeyboardButton(text="🚫 Отменить запись", callback_data=f"admin_cancel_apt:{appointment_id}:{list_source}:{page_str}")
            ])

        action_rows.append([
            InlineKeyboardButton(text="🔙 К списку", callback_data=f"apt_list_back:{list_source}:{page_str}")
        ])

        keyboard = InlineKeyboardMarkup(inline_keyboard=action_rows)
        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")

    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard())
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить запись"), reply_markup=back_keyboard(), parse_mode="HTML")


@dp.callback_query(F.data.startswith("apt_list_back:"))
async def appointment_list_back(callback: CallbackQuery):
    """Вернуться из карточки записи к списку, с которого пришли"""
    _, list_source, page_str = callback.data.split(":")
    page = int(page_str)

    if list_source == "history":
        await admin_appointment_history(callback, page)
    else:
        filter_type = list_source.replace("filter_", "")
        await show_filtered_appointments(callback, page=page, filter_type=filter_type)


@dp.callback_query(F.data.startswith("admin_cancel_apt:"))
async def confirm_cancel_appointment(callback: CallbackQuery):
    """Показать подтверждение отмены записи"""
    await callback.answer()

    # Формат: admin_cancel_apt:{id}:{list_source}:{page} — list_source/page нужны
    # только чтобы знать, куда вернуться при отмене самого подтверждения.
    parts = callback.data.split(":")
    appointment_id = int(parts[1])
    list_source = parts[2] if len(parts) > 2 else "filter_all"
    page = parts[3] if len(parts) > 3 else "0"

    try:
        appointments = await api_request("GET", "/admin/appointments/", api_key=current_api_key.get())
        apt = next((a for a in appointments if a["id"] == appointment_id), None)

        if not apt:
            await callback.answer("Запись не найдена", show_alert=True)
            return

        start = datetime.fromisoformat(apt["start_time"])
        end = datetime.fromisoformat(apt["end_time"])
        start_local = utc_to_local(start)
        end_local = utc_to_local(end)

        text = (
            "⚠️ <b>Отменить эту запись?</b>\n\n"
            f"📅 {start_local.strftime('%d.%m.%Y')} · {start_local.strftime('%H:%M')}–{end_local.strftime('%H:%M')}\n"
            f"👤 {apt['client_name']}\n"
            f"✂️ {apt['service']['name']} · {apt['staff']['name']}\n\n"
            "Клиент автоматически получит уведомление об отмене. "
            "Это действие нельзя отменить."
        )

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Да, отменить", callback_data=f"admin_confirm_cancel:{appointment_id}:{list_source}:{page}"),
                InlineKeyboardButton(text="↩️ Не отменять", callback_data=f"apt_card:{list_source}:{page}:{appointment_id}")
            ]
        ])

        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")

    except Exception as e:
        await callback.message.edit_text(friendly_error_text("Не получилось загрузить запись"), reply_markup=back_keyboard(), parse_mode="HTML")


@dp.callback_query(F.data.startswith("admin_confirm_cancel:"))
async def execute_cancel_appointment(callback: CallbackQuery):
    """Выполнить отмену записи администратором"""
    await callback.answer()

    parts = callback.data.split(":")
    appointment_id = int(parts[1])

    try:
        # Отменяем запись через admin API
        # Backend сам создаст событие и отправит уведомление клиенту через poll_events
        await api_request("POST", f"/admin/appointments/{appointment_id}/cancel/", api_key=current_api_key.get())

        text = (
            "✅ <b>Запись отменена</b>\n\n"
            "Клиент получит уведомление автоматически."
        )

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 К записям", callback_data="admin_all_appointments")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="admin_back")]
        ])

        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")

    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard())
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось отменить запись"), reply_markup=back_keyboard(), parse_mode="HTML")


@dp.callback_query(F.data.startswith("admin_status_completed:"))
async def mark_appointment_completed(callback: CallbackQuery):
    """Отметить запись как выполненную"""
    await callback.answer()

    parts = callback.data.split(":")
    appointment_id = int(parts[1])

    try:
        appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
        apt = next((a for a in appointments if a["id"] == appointment_id), None)

        if not apt:
            await callback.answer("Запись не найдена", show_alert=True)
            return

        await api_request(
            "POST",
            f"/admin/appointments/{appointment_id}/update-status/",
            params={"client_id": apt["client_id"], "new_status": "completed"},
            api_key=current_api_key.get()
        )

        await callback.answer("✅ Отмечено как выполненное", show_alert=True)

        await show_filtered_appointments(callback, page=0, filter_type="unmarked")

    except Exception as e:
        error_msg = "⏳ Слишком много запросов" if "RATE_LIMIT" in str(e) else "❌ Не получилось обновить статус"
        await callback.answer(error_msg, show_alert=True)


@dp.callback_query(F.data.startswith("admin_status_no_show:"))
async def mark_appointment_no_show(callback: CallbackQuery):
    """Отметить запись как 'не пришел'"""
    await callback.answer()

    parts = callback.data.split(":")
    appointment_id = int(parts[1])

    try:
        appointments = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
        apt = next((a for a in appointments if a["id"] == appointment_id), None)

        if not apt:
            await callback.answer("Запись не найдена", show_alert=True)
            return

        await api_request(
            "POST",
            f"/admin/appointments/{appointment_id}/update-status/",
            params={"client_id": apt["client_id"], "new_status": "no_show"},
            api_key=current_api_key.get()
        )

        await callback.answer("Отмечено: клиент не пришёл", show_alert=True)

        await show_filtered_appointments(callback, page=0, filter_type="unmarked")

    except Exception as e:
        error_msg = "⏳ Слишком много запросов" if "RATE_LIMIT" in str(e) else "❌ Не получилось обновить статус"
        await callback.answer(error_msg, show_alert=True)


@dp.callback_query(F.data == "admin_manage_staffs")
async def admin_manage_staffs(callback: CallbackQuery):
    """Меню управления сотрудниками"""
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/", api_key=current_api_key.get())
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard())
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить сотрудников"), reply_markup=back_keyboard(), parse_mode="HTML")
        return

    text = "👥 <b>Сотрудники</b>\n\n"

    if staffs:
        for staff in staffs:
            text += f"• {staff.get('name')} — {staff.get('role', 'без роли')}\n"
    else:
        text += "Пока никого не добавили.\n\nДобавьте первого сотрудника, чтобы клиенты могли к нему записываться."

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить сотрудника", callback_data="admin_add_staff")],
        [InlineKeyboardButton(text="🔗 Привязать услуги", callback_data="admin_assign_services")] if staffs else [],
        [InlineKeyboardButton(text="🗑 Удалить сотрудника", callback_data="admin_delete_staff")] if staffs else [],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
    ])
    keyboard.inline_keyboard = [row for row in keyboard.inline_keyboard if row]
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data == "admin_manage_services")
async def admin_manage_services(callback: CallbackQuery):
    """Меню управления услугами"""
    await callback.answer()
    try:
        services = await api_request("GET", "/admin/services/", api_key=current_api_key.get())
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard())
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить услуги"), reply_markup=back_keyboard(), parse_mode="HTML")
        return

    text = "🛠️ <b>Услуги</b>\n\n"

    if services:
        for service in services:
            text += f"• {service.get('name')} — {service.get('price', '0')}₽, {service.get('duration_minutes', '0')} мин\n"
    else:
        text += "Пока ни одной услуги не добавлено.\n\nДобавьте первую услугу, чтобы клиенты могли на неё записаться."

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить услугу", callback_data="admin_add_service")],
        [InlineKeyboardButton(text="🗑 Удалить услугу", callback_data="admin_delete_service")] if services else [],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
    ])
    keyboard.inline_keyboard = [row for row in keyboard.inline_keyboard if row]
    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data == "admin_create_appointment")
async def admin_create_appointment_start(callback: CallbackQuery, state: FSMContext):
    """Начало создания записи администратором"""
    await callback.answer()

    try:
        services = await api_request("GET", "/api/v1/services/", api_key=current_api_key.get())

        if not services:
            await callback.message.edit_text(
                "🤷 <b>Сначала нужны услуги и сотрудники</b>\n\n"
                "Добавьте хотя бы одну услугу, прежде чем создавать запись вручную.",
                reply_markup=back_keyboard(),
                parse_mode="HTML"
            )
            return

        buttons = []
        for service in services:
            buttons.append([InlineKeyboardButton(
                text=f"✂️ {service['name']} · {service['price']}₽ · {service['duration_minutes']} мин",
                callback_data=f"admin_book_service:{service['id']}"
            )])

        buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="admin_book_cancel")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text(
            "➕ <b>Новая запись · Шаг 1 из 4</b>\n\nВыберите услугу:",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.set_state(AdminBookingStates.choosing_service)
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard())
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить услуги"), reply_markup=back_keyboard(), parse_mode="HTML")


@dp.callback_query(F.data == "admin_book_cancel")
async def admin_book_cancel(callback: CallbackQuery, state: FSMContext):
    """Отмена создания записи администратором — возврат в админ-панель"""
    await state.clear()
    await callback.answer("Отменено")
    await send_admin_panel(callback.message, edit=True)


@dp.callback_query(F.data.startswith("admin_book_service:"))
async def admin_book_select_service(callback: CallbackQuery, state: FSMContext):
    """Выбор услуги для записи, созданной администратором"""
    await callback.answer()
    service_id = int(callback.data.split(":")[1])

    try:
        services = await api_request("GET", "/api/v1/services/", api_key=current_api_key.get())
        service = next((s for s in services if s["id"] == service_id), None)
        if not service:
            await callback.message.edit_text(
                friendly_error_text("Эта услуга больше недоступна"),
                reply_markup=back_keyboard(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        await state.update_data(
            service_id=service_id,
            service_name=service["name"],
            service_price=service["price"],
            duration_minutes=service["duration_minutes"],
        )

        staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/", api_key=current_api_key.get())

        if not staffs:
            await callback.message.edit_text(
                "🤷 <b>Нет мастеров для этой услуги</b>\n\n"
                "Привяжите сотрудника к услуге, прежде чем создавать запись.",
                reply_markup=back_keyboard(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        buttons = []
        for staff in staffs:
            buttons.append([InlineKeyboardButton(
                text=f"👤 {staff['name']} · {staff['role']}",
                callback_data=f"admin_book_staff:{staff['id']}"
            )])
        buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="admin_book_cancel")])

        keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
        await callback.message.edit_text(
            f"➕ <b>Новая запись · Шаг 2 из 4</b>\n\n"
            f"✅ Услуга: {service['name']}\n\n"
            f"Выберите мастера:",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.set_state(AdminBookingStates.choosing_staff)
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.", reply_markup=back_keyboard())
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось загрузить мастеров"), reply_markup=back_keyboard(), parse_mode="HTML")
        await state.clear()


@dp.callback_query(F.data.startswith("admin_book_staff:"))
async def admin_book_select_staff(callback: CallbackQuery, state: FSMContext):
    """Выбор мастера — показываем дни со свободными слотами"""
    await callback.answer()
    staff_id = int(callback.data.split(":")[1])

    data = await state.get_data()
    service_id = data.get("service_id")
    if not service_id:
        await callback.message.edit_text(
            friendly_error_text("Данные потерялись, начните заново"),
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    await state.update_data(staff_id=staff_id)

    try:
        free_days = await api_request(
            "GET",
            f"/api/v1/staffs/{staff_id}/free-days/",
            params={"service_id": service_id},
            api_key=current_api_key.get()
        )
    except Exception:
        await callback.message.edit_text(
            friendly_error_text("Не получилось загрузить свободные дни"),
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    if isinstance(free_days, dict):
        free_days = free_days.get("days", []) or list(free_days.values())

    if not free_days or not isinstance(free_days, list):
        await callback.message.edit_text(
            "📭 <b>Нет свободных слотов</b>\n\n"
            "У этого мастера нет свободного времени на ближайший месяц.",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    buttons = []
    for day in free_days[:14]:
        date_value = day.get("date") if isinstance(day, dict) else str(day)
        slots_count = day.get("slots_count", "?") if isinstance(day, dict) else "?"
        if not date_value:
            continue
        try:
            date_obj = datetime.strptime(date_value, "%Y-%m-%d")
        except ValueError:
            continue
        buttons.append([InlineKeyboardButton(
            text=f"{date_obj.strftime('%d.%m')} · {slots_count} св.",
            callback_data=f"admin_book_date:{date_value}"
        )])

    buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="admin_book_cancel")])

    data = await state.get_data()
    service_name = data.get("service_name", "")

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        f"➕ <b>Новая запись · Шаг 3 из 4</b>\n\n"
        f"✅ Услуга: {service_name}\n\n"
        f"Выберите дату:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )
    await state.set_state(AdminBookingStates.choosing_date)


@dp.callback_query(F.data.startswith("admin_book_date:"))
async def admin_book_select_date(callback: CallbackQuery, state: FSMContext):
    """Выбор даты — показываем свободное время"""
    await callback.answer()
    date_str = callback.data.split(":")[1]

    data = await state.get_data()
    staff_id = data.get("staff_id")
    service_id = data.get("service_id")
    service_name = data.get("service_name", "")

    if not staff_id or not service_id:
        await callback.message.edit_text(
            friendly_error_text("Данные потерялись, начните заново"),
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    await state.update_data(date=date_str)

    try:
        free_slots = await api_request(
            "GET",
            f"/api/v1/staffs/{staff_id}/free-slots/",
            params={"date": date_str, "service_id": service_id},
            api_key=current_api_key.get()
        )
    except Exception:
        await callback.message.edit_text(
            friendly_error_text("Не получилось загрузить свободное время"),
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    if not free_slots or (isinstance(free_slots, dict) and "detail" in free_slots):
        await callback.message.edit_text(
            "📭 <b>На эту дату нет свободных мест</b>\n\nВыберите другой день.",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    times = []
    time_values = []
    for slot in free_slots:
        slot_value = slot.get("start_time") or slot.get("time") or slot.get("slot") if isinstance(slot, dict) else slot
        if not slot_value:
            continue
        try:
            dt = datetime.fromisoformat(str(slot_value))
        except Exception:
            continue
        local_dt = utc_to_local(dt)
        times.append(local_dt.strftime("%H:%M"))
        time_values.append(str(slot_value))

    if not times:
        await callback.message.edit_text(
            "📭 <b>На эту дату нет свободных мест</b>\n\nВыберите другой день.",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )
        await state.clear()
        return

    await state.update_data(available_slots=time_values)

    buttons = []
    row = []
    for idx, time_str in enumerate(times):
        row.append(InlineKeyboardButton(text=time_str, callback_data=f"admin_book_time:{idx}"))
        if len(row) == 4:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([InlineKeyboardButton(text="❌ Отменить", callback_data="admin_book_cancel")])

    date_obj = datetime.strptime(date_str, "%Y-%m-%d")

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        f"➕ <b>Новая запись · Шаг 4 из 4</b>\n\n"
        f"✅ Услуга: {service_name}\n"
        f"✅ Дата: {date_obj.strftime('%d.%m.%Y')}\n\n"
        f"Выберите время:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )
    await state.set_state(AdminBookingStates.choosing_time)


@dp.callback_query(F.data.startswith("admin_book_time:"))
async def admin_book_select_time(callback: CallbackQuery, state: FSMContext):
    """Выбор времени — запрашиваем имя клиента"""
    await callback.answer()

    try:
        slot_idx = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await callback.message.edit_text(friendly_error_text("Не получилось определить время"), reply_markup=back_keyboard(), parse_mode="HTML")
        await state.clear()
        return

    data = await state.get_data()
    available_slots = data.get("available_slots", [])

    if slot_idx >= len(available_slots):
        await callback.message.edit_text(friendly_error_text("Это время больше недоступно"), reply_markup=back_keyboard(), parse_mode="HTML")
        await state.clear()
        return

    start_time_str = available_slots[slot_idx]
    duration_minutes = data.get("duration_minutes", 60)

    try:
        start_time = datetime.fromisoformat(start_time_str)
    except Exception:
        await callback.message.edit_text(friendly_error_text("Не получилось обработать время"), reply_markup=back_keyboard(), parse_mode="HTML")
        await state.clear()
        return

    end_time = start_time + timedelta(minutes=duration_minutes)

    await state.update_data(start_time=start_time.isoformat(), end_time=end_time.isoformat())

    await callback.message.edit_text(
        "✏️ <b>Имя клиента</b>\n\nВведите имя клиента, на которого оформляем запись:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить", callback_data="admin_book_cancel")]]),
        parse_mode="HTML"
    )
    await state.set_state(AdminBookingStates.entering_name)


@dp.message(AdminBookingStates.entering_name)
async def admin_book_enter_name(message: Message, state: FSMContext):
    """Получение имени клиента"""
    client_name = message.text.strip()
    if not client_name:
        await message.answer("Имя не может быть пустым. Введите имя клиента:")
        return

    await state.update_data(client_name=client_name)
    safe_client_name = html.escape(client_name)
    await message.answer(
        f"📞 <b>Имя: {safe_client_name}</b>\n\nВведите номер телефона клиента:\nНапример: +79991234567",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить", callback_data="admin_book_cancel")]]),
        parse_mode="HTML"
    )
    await state.set_state(AdminBookingStates.entering_phone)


@dp.message(AdminBookingStates.entering_phone)
async def admin_book_enter_phone(message: Message, state: FSMContext):
    """Получение телефона и создание записи администратором"""
    phone = message.text.strip()
    if not phone or len(phone) < 10:
        await message.answer("Похоже, номер указан неверно. Попробуйте ещё раз, например: +79991234567")
        return

    data = await state.get_data()
    client_name = data.get("client_name")
    start_time = data.get("start_time")
    end_time = data.get("end_time")
    service_id = data.get("service_id")
    staff_id = data.get("staff_id")

    if not all([client_name, start_time, end_time, service_id, staff_id]):
        await message.answer(friendly_error_text("Данные потерялись, начните заново"), parse_mode="HTML")
        await state.clear()
        return

    # У клиентов, созданных вручную администратором, нет реального Telegram ID.
    # Реальные tg_id всегда положительные, поэтому генерируем отрицательный,
    # детерминированный по номеру телефона (через стабильный hashlib, а не
    # встроенный hash(), который рандомизируется между перезапусками процесса) —
    # повторная ручная запись на тот же номер попадёт к тому же клиенту.
    phone_hash = int(hashlib.sha256(phone.encode("utf-8")).hexdigest(), 16)
    synthetic_tg_id = -(phone_hash % (10 ** 9) + 1)

    try:
        client_response = await api_request(
            "POST",
            "/api/v1/clients/get-or-create/",
            params={"tg_id": synthetic_tg_id, "client_name": client_name, "phone": phone},
            api_key=current_api_key.get()
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного.")
        else:
            await message.answer(friendly_error_text("Не получилось сохранить данные клиента"), parse_mode="HTML")
        await state.clear()
        return

    client_id = None
    if isinstance(client_response, dict):
        client_obj = client_response.get("client")
        if isinstance(client_obj, dict):
            client_id = client_obj.get("id")

    if not client_id:
        await message.answer(friendly_error_text("Не получилось определить клиента"), parse_mode="HTML")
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
        result = await api_request("POST", "/api/v1/appointments/create/", appointment_data, api_key=current_api_key.get())
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного.")
        elif "APPOINTMENT_LIMIT_REACHED" in str(e):
            await message.answer(
                "📌 <b>У клиента уже максимум активных записей</b>\n\n"
                "Отмените одну из существующих записей клиента, прежде чем создавать новую.",
                parse_mode="HTML"
            )
        else:
            await message.answer(friendly_error_text("Не получилось создать запись"), parse_mode="HTML")
        await state.clear()
        return

    start_dt = datetime.fromisoformat(start_time)
    end_dt = datetime.fromisoformat(end_time)
    start_local = utc_to_local(start_dt)
    end_local = utc_to_local(end_dt)
    safe_client_name = html.escape(str(client_name or ""))

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 К записям", callback_data="admin_all_appointments")],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="admin_back")]
    ])

    await message.answer(
        f"✅ <b>Готово! Запись создана</b>\n\n"
        f"✂️ Услуга: {result['service']['name']}\n"
        f"👤 Мастер: {result['staff']['name']}\n"
        f"🙋 Клиент: {safe_client_name}\n"
        f"📅 Дата: {start_local.strftime('%d.%m.%Y')}\n"
        f"⏰ Время: {start_local.strftime('%H:%M')}–{end_local.strftime('%H:%M')}",
        reply_markup=keyboard,
        parse_mode="HTML"
    )
    await state.clear()


@dp.callback_query(F.data == "admin_back")
async def admin_back(callback: CallbackQuery):
    """Вернуться в админ-панель"""
    await callback.answer()
    await send_admin_panel(callback.message, edit=True)


@dp.callback_query(F.data == "admin_manage_schedule")
async def admin_manage_schedule(callback: CallbackQuery):
    """Меню управления графиком работы"""
    await callback.answer()

    text = (
        "📅 <b>График работы</b>\n\n"
        "Здесь можно:\n"
        "• отметить выходной день\n"
        "• задать особое время работы на конкретную дату\n"
        "• посмотреть все исключения из обычного графика"
    )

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
        "📅 <b>Новое исключение · Шаг 1 из 2</b>\n\n"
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
        date_obj = datetime.strptime(message.text.strip(), "%d.%m.%Y")
        date_str = date_obj.strftime("%Y-%m-%d")

        await state.update_data(exception_date=date_str)

        text = (
            f"📅 <b>Новое исключение · Шаг 2 из 2</b>\n\n"
            f"✅ Дата: {message.text}\n\n"
            "Каким будет этот день?"
        )

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Выходной (не работаем)", callback_data="exception_type_nonworking")],
            [InlineKeyboardButton(text="⏰ Особое время работы", callback_data="exception_type_custom")],
            [InlineKeyboardButton(text="🔙 Отменить", callback_data="admin_manage_schedule")]
        ])

        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")

    except ValueError:
        await message.answer(
            "❌ Не получилось распознать дату. Используйте формат <code>ДД.ММ.ГГГГ</code>\n"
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
        await callback.message.edit_text(
            friendly_error_text("Дата потерялась, начните заново"),
            reply_markup=back_keyboard("admin_manage_schedule"),
            parse_mode="HTML"
        )
        await state.clear()
        return

    try:
        await api_request(
            "POST",
            f"/admin/schedule-exception/?date={date_str}&is_working=false",
            api_key=current_api_key.get()
        )

        date_obj = datetime.strptime(date_str, "%Y-%m-%d")

        text = (
            "✅ <b>Выходной добавлен</b>\n\n"
            f"📅 {date_obj.strftime('%d.%m.%Y')} — не работаем"
        )

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 К списку исключений", callback_data="admin_list_exceptions")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="admin_back")]
        ])

        await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")
        await state.clear()

    except Exception as e:
        await callback.message.edit_text(friendly_error_text("Не получилось сохранить исключение"), reply_markup=back_keyboard("admin_manage_schedule"), parse_mode="HTML")
        await state.clear()


@dp.callback_query(F.data == "exception_type_custom")
async def exception_type_custom(callback: CallbackQuery, state: FSMContext):
    """Запрос времени начала для особого графика"""
    await callback.answer()

    text = (
        "⏰ <b>Особое время работы</b>\n\n"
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
        datetime.strptime(message.text.strip(), "%H:%M")

        await state.update_data(custom_start=message.text.strip())

        text = (
            f"⏰ Начало: <b>{message.text}</b>\n\n"
            "Теперь введите время окончания работы в формате <code>ЧЧ:ММ</code>\n"
            "Например: <code>16:00</code>"
        )

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="❌ Отменить", callback_data="admin_manage_schedule")]
        ])

        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
        await state.set_state(AdminStates.waiting_custom_end)

    except ValueError:
        await message.answer(
            "❌ Не получилось распознать время. Используйте формат <code>ЧЧ:ММ</code>\n"
            "Например: <code>10:00</code>",
            parse_mode="HTML"
        )


@dp.message(AdminStates.waiting_custom_end)
async def process_custom_end_time(message: Message, state: FSMContext):
    """Обработка времени окончания и создание исключения"""
    try:
        datetime.strptime(message.text.strip(), "%H:%M")

        data = await state.get_data()
        date_str = data.get("exception_date")
        custom_start = data.get("custom_start")
        custom_end = message.text.strip()

        if not date_str or not custom_start:
            await message.answer(friendly_error_text("Данные потерялись, начните заново"), parse_mode="HTML")
            await state.clear()
            return

        await api_request(
            "POST",
            f"/admin/schedule-exception/?date={date_str}&is_working=true&custom_start={custom_start}&custom_end={custom_end}",
            api_key=current_api_key.get()
        )

        date_obj = datetime.strptime(date_str, "%Y-%m-%d")

        text = (
            "✅ <b>Особое время работы добавлено</b>\n\n"
            f"📅 {date_obj.strftime('%d.%m.%Y')}\n"
            f"⏰ {custom_start}–{custom_end}"
        )

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📋 К списку исключений", callback_data="admin_list_exceptions")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="admin_back")]
        ])

        await message.answer(text, reply_markup=keyboard, parse_mode="HTML")
        await state.clear()

    except ValueError:
        await message.answer(
            "❌ Не получилось распознать время. Используйте формат <code>ЧЧ:ММ</code>\n"
            "Например: <code>16:00</code>",
            parse_mode="HTML"
        )
    except Exception as e:
        await message.answer(friendly_error_text("Не получилось сохранить исключение"), parse_mode="HTML")
        await state.clear()


@dp.callback_query(F.data == "admin_list_exceptions")
async def admin_list_exceptions(callback: CallbackQuery):
    """Показать список всех исключений"""
    await callback.answer()

    try:
        exceptions = await api_request("GET", "/admin/schedule-exceptions/", api_key=current_api_key.get())

        if not exceptions:
            text = "📋 <b>Исключения в графике</b>\n\nПока ни одного исключения нет — бизнес работает по обычному графику."
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="➕ Добавить", callback_data="admin_add_exception")],
                [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_manage_schedule")]
            ])
        else:
            text = f"📋 <b>Исключения в графике</b> · {len(exceptions)}\n\n"

            keyboard_buttons = []

            for exc in exceptions:
                date_obj = datetime.strptime(exc["date"], "%Y-%m-%d")
                date_str = date_obj.strftime("%d.%m.%Y")

                if exc["is_working"]:
                    status = f"⏰ {exc['custom_start_time']}–{exc['custom_end_time']}"
                else:
                    status = "❌ Выходной"

                text += f"📅 {date_str} · {status}\n"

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
        await callback.message.edit_text(friendly_error_text("Не получилось загрузить исключения"), reply_markup=back_keyboard("admin_manage_schedule"), parse_mode="HTML")


@dp.callback_query(F.data.startswith("delete_exception_"))
async def delete_exception(callback: CallbackQuery):
    """Удаление исключения"""
    await callback.answer()

    exception_id = int(callback.data.split("_")[2])

    try:
        await api_request("DELETE", f"/admin/schedule-exception/{exception_id}", api_key=current_api_key.get())

        await callback.answer("✅ Исключение удалено", show_alert=True)
        await admin_list_exceptions(callback)

    except Exception as e:
        await callback.answer("❌ Не получилось удалить", show_alert=True)