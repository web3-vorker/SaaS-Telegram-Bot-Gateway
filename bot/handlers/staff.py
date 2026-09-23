# Хендлеры управления сотрудниками

from aiogram import F
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from bot.init_bot import dp
from bot.states import AdminStates
from bot.utils import api_request
from bot.utils.api import get_client_profile


def friendly_error_text(prefix: str = "Не получилось выполнить действие") -> str:
    return (
        f"❌ <b>{prefix}</b>\n\n"
        "Похоже, что-то пошло не так. Попробуйте ещё раз через минуту."
    )


# ========== УПРАВЛЕНИЕ СОТРУДНИКАМИ ==========

@dp.callback_query(F.data == "admin_add_staff")
async def admin_add_staff_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления сотрудника"""
    await callback.answer()
    await callback.message.edit_text(
        "👤 <b>Новый сотрудник · Шаг 1 из 2</b>\n\nВведите имя сотрудника:",
        parse_mode="HTML"
    )
    await state.set_state(AdminStates.add_staff_name)


@dp.message(AdminStates.add_staff_name)
async def admin_add_staff_name(message: Message, state: FSMContext):
    """Получение имени сотрудника"""
    staff_name = message.text.strip()
    if not staff_name:
        await message.answer("Имя не может быть пустым. Введите имя сотрудника:")
        return

    await state.update_data(staff_name=staff_name)
    await message.answer(
        f"👤 <b>Новый сотрудник · Шаг 2 из 2</b>\n\n"
        f"✅ Имя: {staff_name}\n\n"
        f"Введите должность (например: Мастер, Парикмахер, Барбер):",
        parse_mode="HTML"
    )
    await state.set_state(AdminStates.add_staff_role)


@dp.message(AdminStates.add_staff_role)
async def admin_add_staff_role(message: Message, state: FSMContext):
    """Получение должности и создание сотрудника"""
    staff_role = message.text.strip()
    if not staff_role:
        await message.answer("Должность не может быть пустой. Введите должность:")
        return

    data = await state.get_data()
    staff_name = data.get("staff_name")

    # Получаем business_id
    try:
        client_data = await get_client_profile(message.from_user.id, message.from_user.first_name)
        business_id = client_data["client"]["business_id"]
    except Exception as e:
        await message.answer(friendly_error_text("Не получилось определить ваш бизнес"), parse_mode="HTML")
        await state.clear()
        return

    # Создаем сотрудника
    try:
        staff_data = {
            "name": staff_name,
            "role": staff_role,
            "business_id": business_id
        }
        result = await api_request("POST", "/admin/staff/", staff_data)

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔗 Привязать услуги", callback_data="admin_assign_services")],
            [InlineKeyboardButton(text="🔙 К сотрудникам", callback_data="admin_manage_staffs")]
        ])

        await message.answer(
            f"✅ <b>Готово! Сотрудник добавлен</b>\n\n"
            f"👤 {staff_name}\n"
            f"💼 {staff_role}\n\n"
            f"Чтобы клиенты могли записаться к нему, привяжите подходящие услуги.",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.clear()
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного.")
        else:
            await message.answer(friendly_error_text("Не получилось создать сотрудника"), parse_mode="HTML")
        await state.clear()


@dp.callback_query(F.data == "admin_delete_staff")
async def admin_delete_staff_start(callback: CallbackQuery):
    """Выбор сотрудника для удаления"""
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except Exception as e:
        await callback.message.edit_text(friendly_error_text("Не получилось загрузить сотрудников"), parse_mode="HTML")
        return

    if not staffs:
        await callback.message.edit_text(
            "👥 <b>Удаление сотрудника</b>\n\nУ вас пока нет сотрудников.",
            parse_mode="HTML"
        )
        return

    buttons = []
    for staff in staffs:
        buttons.append([InlineKeyboardButton(
            text=f"{staff['name']} · {staff['role']}",
            callback_data=f"delete_staff_{staff['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_manage_staffs")])

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🗑 <b>Удаление сотрудника</b>\n\nКого удалить?",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.regexp(r"^delete_staff_\d+$"))
async def admin_delete_staff_confirm_screen(callback: CallbackQuery):
    """Показать подтверждение перед удалением сотрудника"""
    await callback.answer()
    staff_id = int(callback.data.split("_")[2])

    try:
        staffs = await api_request("GET", "/admin/staffs/")
        staff = next((s for s in staffs if s["id"] == staff_id), None)
    except Exception:
        staff = None

    if not staff:
        await callback.message.edit_text(
            friendly_error_text("Этот сотрудник уже не существует"),
            parse_mode="HTML"
        )
        return

    text = (
        "⚠️ <b>Удалить сотрудника?</b>\n\n"
        f"👤 {staff['name']}\n"
        f"💼 {staff['role']}\n\n"
        "Это действие нельзя отменить. Привязки к услугам и история "
        "записей будут сохранены, но новые записи к этому сотруднику "
        "станут недоступны."
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"delete_staff_confirmed_{staff_id}")],
        [InlineKeyboardButton(text="↩️ Отмена", callback_data="admin_manage_staffs")],
    ])

    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data.startswith("delete_staff_confirmed_"))
async def admin_delete_staff_confirm(callback: CallbackQuery):
    """Удаление сотрудника после подтверждения"""
    await callback.answer()
    staff_id = int(callback.data.split("_")[3])

    try:
        client_data = await get_client_profile(callback.from_user.id, callback.from_user.first_name)
        business_id = client_data["client"]["business_id"]

        await api_request("DELETE", f"/admin/staff/{staff_id}?business_id={business_id}")

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 К сотрудникам", callback_data="admin_manage_staffs")]
        ])
        await callback.message.edit_text(
            "✅ <b>Сотрудник удалён</b>",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.")
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось удалить сотрудника"), parse_mode="HTML")


# ========== ПРИВЯЗКА УСЛУГ К СОТРУДНИКАМ ==========

@dp.callback_query(F.data == "admin_assign_services")
async def admin_assign_services_start(callback: CallbackQuery):
    """Выбор сотрудника для привязки услуг"""
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except Exception as e:
        await callback.message.edit_text(friendly_error_text("Не получилось загрузить сотрудников"), parse_mode="HTML")
        return

    if not staffs:
        await callback.message.edit_text(
            "🔗 <b>Привязка услуг</b>\n\nСначала добавьте хотя бы одного сотрудника.",
            parse_mode="HTML"
        )
        return

    buttons = []
    for staff in staffs:
        buttons.append([InlineKeyboardButton(
            text=f"👤 {staff['name']} · {staff['role']}",
            callback_data=f"assign_staff_{staff['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_manage_staffs")])

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🔗 <b>Привязка услуг</b>\n\nК какому сотруднику привязать услуги?",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("assign_staff_"))
async def admin_assign_services_select(callback: CallbackQuery, state: FSMContext):
    """Показ услуг для привязки"""
    await callback.answer()
    staff_id = int(callback.data.split("_")[2])

    try:
        # Получаем все услуги
        services = await api_request("GET", "/admin/services/")
        # Получаем уже привязанные услуги для этого сотрудника
        staff_services = await api_request("GET", f"/api/v1/services/{staff_id}/staffs/")

        # Создаем список ID привязанных услуг
        assigned_service_ids = [s['id'] for s in staff_services] if staff_services else []
    except Exception as e:
        await callback.message.edit_text(friendly_error_text("Не получилось загрузить услуги"), parse_mode="HTML")
        return

    if not services:
        await callback.message.edit_text(
            "🔗 <b>Привязка услуг</b>\n\nСначала добавьте хотя бы одну услугу.",
            parse_mode="HTML"
        )
        return

    # Сохраняем данные в состояние
    await state.update_data(staff_id=staff_id, selected_services=assigned_service_ids)

    # Создаем кнопки с чекбоксами
    buttons = []
    for service in services:
        is_selected = service['id'] in assigned_service_ids
        checkbox = "✅" if is_selected else "☐"
        buttons.append([InlineKeyboardButton(
            text=f"{checkbox} {service['name']} · {service['price']}₽",
            callback_data=f"toggle_service_{service['id']}"
        )])

    buttons.append([InlineKeyboardButton(text="💾 Сохранить", callback_data="save_staff_services")])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_assign_services")])

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🔗 <b>Выберите услуги</b>\n\n"
        "Отметьте услуги, которые умеет делать этот сотрудник. "
        "Можно выбрать несколько.",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("toggle_service_"))
async def admin_toggle_service(callback: CallbackQuery, state: FSMContext):
    """Переключение выбора услуги"""
    await callback.answer()
    service_id = int(callback.data.split("_")[2])

    data = await state.get_data()
    selected_services = data.get("selected_services", [])

    # Переключаем выбор
    if service_id in selected_services:
        selected_services.remove(service_id)
    else:
        selected_services.append(service_id)

    await state.update_data(selected_services=selected_services)

    # Обновляем кнопки
    try:
        services = await api_request("GET", "/admin/services/")
    except Exception as e:
        await callback.message.edit_text(friendly_error_text("Не получилось загрузить услуги"), parse_mode="HTML")
        return

    buttons = []
    for service in services:
        is_selected = service['id'] in selected_services
        checkbox = "✅" if is_selected else "☐"
        buttons.append([InlineKeyboardButton(
            text=f"{checkbox} {service['name']} · {service['price']}₽",
            callback_data=f"toggle_service_{service['id']}"
        )])

    buttons.append([InlineKeyboardButton(text="💾 Сохранить", callback_data="save_staff_services")])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_assign_services")])

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🔗 <b>Выберите услуги</b>\n\n"
        "Отметьте услуги, которые умеет делать этот сотрудник. "
        "Можно выбрать несколько.",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "save_staff_services")
async def admin_save_staff_services(callback: CallbackQuery, state: FSMContext):
    """Сохранение привязок услуг к сотруднику"""
    await callback.answer()

    data = await state.get_data()
    staff_id = data.get("staff_id")
    selected_services = data.get("selected_services", [])

    try:
        client_data = await get_client_profile(callback.from_user.id, callback.from_user.first_name)
        business_id = client_data["client"]["business_id"]

        # Создаем новые привязки
        for service_id in selected_services:
            staff_service_data = {
                "staff_id": staff_id,
                "service_id": service_id,
                "business_id": business_id
            }
            await api_request("POST", "/admin/staff-service/", staff_service_data)

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 К сотрудникам", callback_data="admin_manage_staffs")]
        ])

        count = len(selected_services)
        await callback.message.edit_text(
            f"✅ <b>Готово! Привязано услуг: {count}</b>",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.clear()
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.")
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось сохранить привязки"), parse_mode="HTML")
        await state.clear()