# Хендлеры управления сотрудниками

import asyncio

from aiogram import F
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from bot.init_bot import dp
from bot.states import AdminStates
from bot.utils import api_request
from bot.utils.api import get_client_profile


# ========== УПРАВЛЕНИЕ СОТРУДНИКАМИ ==========

@dp.callback_query(F.data == "admin_add_staff")
async def admin_add_staff_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления сотрудника"""
    await callback.answer()
    await callback.message.edit_text(
        "👤 <b>Добавление сотрудника</b>\n\nВведите имя сотрудника:",
        parse_mode="HTML"
    )
    await state.set_state(AdminStates.add_staff_name)


@dp.message(AdminStates.add_staff_name)
async def admin_add_staff_name(message: Message, state: FSMContext):
    """Получение имени сотрудника"""
    staff_name = message.text.strip()
    if not staff_name:
        await message.answer("Пожалуйста, введите имя сотрудника.")
        return
    
    await state.update_data(staff_name=staff_name)
    await message.answer(
        f"👤 Имя: {staff_name}\n\nТеперь введите должность (например: Мастер, Парикмахер, Барбер):"
    )
    await state.set_state(AdminStates.add_staff_role)


@dp.message(AdminStates.add_staff_role)
async def admin_add_staff_role(message: Message, state: FSMContext):
    """Получение должности и создание сотрудника"""
    staff_role = message.text.strip()
    if not staff_role:
        await message.answer("Пожалуйста, введите должность.")
        return
    
    data = await state.get_data()
    staff_name = data.get("staff_name")
    
    # Получаем business_id
    try:
        client_data = await get_client_profile(message.from_user.id, message.from_user.first_name)
        business_id = client_data["client"]["business_id"]
    except Exception as e:
        await message.answer(f"❌ Ошибка получения данных бизнеса: {str(e)}")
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
        
        await message.answer(
            f"✅ Сотрудник успешно добавлен!\n\n"
            f"👤 Имя: {staff_name}\n"
            f"💼 Должность: {staff_role}"
        )
        await state.clear()
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного.")
        else:
            await message.answer(f"❌ Ошибка при создании сотрудника: {str(e)}")
        await state.clear()


@dp.callback_query(F.data == "admin_delete_staff")
async def admin_delete_staff_start(callback: CallbackQuery):
    """Выбор сотрудника для удаления"""
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except Exception as e:
        await callback.message.edit_text(f"❌ Ошибка: {str(e)}")
        return
    
    if not staffs:
        await callback.message.edit_text("У вас нет сотрудников для удаления.")
        return
    
    buttons = []
    for staff in staffs:
        buttons.append([InlineKeyboardButton(
            text=f"{staff['name']} - {staff['role']}",
            callback_data=f"delete_staff_{staff['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="< Назад", callback_data="admin_manage_staffs")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🗑 <b>Удаление сотрудника</b>\n\nВыберите сотрудника для удаления:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("delete_staff_"))
async def admin_delete_staff_confirm(callback: CallbackQuery):
    """Удаление сотрудника"""
    await callback.answer()
    staff_id = int(callback.data.split("_")[2])
    
    try:
        client_data = await get_client_profile(callback.from_user.id, callback.from_user.first_name)
        business_id = client_data["client"]["business_id"]
        
        await api_request("DELETE", f"/admin/staff/{staff_id}?business_id={business_id}")
        await callback.message.edit_text("✅ Сотрудник успешно удален!")
        
        # Возвращаемся в меню управления сотрудниками через 2 секунды
        await asyncio.sleep(2)
        from bot.handlers.admin import admin_manage_staffs
        await admin_manage_staffs(callback)
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.")
        else:
            await callback.message.edit_text(f"❌ Ошибка при удалении: {str(e)}")


# ========== ПРИВЯЗКА УСЛУГ К СОТРУДНИКАМ ==========

@dp.callback_query(F.data == "admin_assign_services")
async def admin_assign_services_start(callback: CallbackQuery):
    """Выбор сотрудника для привязки услуг"""
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except Exception as e:
        await callback.message.edit_text(f"❌ Ошибка: {str(e)}")
        return
    
    if not staffs:
        await callback.message.edit_text("У вас нет сотрудников.")
        return
    
    buttons = []
    for staff in staffs:
        buttons.append([InlineKeyboardButton(
            text=f"{staff['name']} - {staff['role']}",
            callback_data=f"assign_staff_{staff['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="< Назад", callback_data="admin_manage_staffs")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🔗 <b>Привязка услуг</b>\n\nВыберите сотрудника:",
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
        await callback.message.edit_text(f"❌ Ошибка: {str(e)}")
        return
    
    if not services:
        await callback.message.edit_text("У вас нет услуг для привязки.")
        return
    
    # Сохраняем данные в состояние
    await state.update_data(staff_id=staff_id, selected_services=assigned_service_ids)
    
    # Создаем кнопки с чекбоксами
    buttons = []
    for service in services:
        is_selected = service['id'] in assigned_service_ids
        checkbox = "✅" if is_selected else "☐"
        buttons.append([InlineKeyboardButton(
            text=f"{checkbox} {service['name']} - {service['price']}₽",
            callback_data=f"toggle_service_{service['id']}"
        )])
    
    buttons.append([InlineKeyboardButton(text="💾 Сохранить", callback_data="save_staff_services")])
    buttons.append([InlineKeyboardButton(text="< Назад", callback_data="admin_assign_services")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🔗 <b>Выберите услуги</b>\n\nОтметьте услуги, которые может делать этот сотрудник:",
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
        await callback.message.edit_text(f"❌ Ошибка: {str(e)}")
        return
    
    buttons = []
    for service in services:
        is_selected = service['id'] in selected_services
        checkbox = "✅" if is_selected else "☐"
        buttons.append([InlineKeyboardButton(
            text=f"{checkbox} {service['name']} - {service['price']}₽",
            callback_data=f"toggle_service_{service['id']}"
        )])
    
    buttons.append([InlineKeyboardButton(text="💾 Сохранить", callback_data="save_staff_services")])
    buttons.append([InlineKeyboardButton(text="< Назад", callback_data="admin_assign_services")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🔗 <b>Выберите услуги</b>\n\nОтметьте услуги, которые может делать этот сотрудник:",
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
        
        await callback.message.edit_text("✅ Услуги успешно привязаны!")
        await state.clear()
        
        # Возвращаемся в меню через 2 секунды
        await asyncio.sleep(2)
        from bot.handlers.admin import admin_manage_staffs
        await admin_manage_staffs(callback)
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.")
        else:
            await callback.message.edit_text(f"❌ Ошибка при сохранении: {str(e)}")
        await state.clear()