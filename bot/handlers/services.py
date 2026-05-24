# Хендлеры управления услугами

import asyncio

from aiogram import F
from aiogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext

from bot.init_bot import dp
from bot.states import AdminStates
from bot.utils import api_request
from bot.utils.api import get_client_profile


# ========== УПРАВЛЕНИЕ УСЛУГАМИ ==========

@dp.callback_query(F.data == "admin_add_service")
async def admin_add_service_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления услуги"""
    await callback.answer()
    await callback.message.edit_text(
        "🛠️ <b>Добавление услуги</b>\n\nВведите название услуги:",
        parse_mode="HTML"
    )
    await state.set_state(AdminStates.add_service_name)


@dp.message(AdminStates.add_service_name)
async def admin_add_service_name(message: Message, state: FSMContext):
    """Получение названия услуги"""
    service_name = message.text.strip()
    if not service_name:
        await message.answer("Пожалуйста, введите название услуги.")
        return
    
    await state.update_data(service_name=service_name)
    await message.answer(
        f"🛠️ Название: {service_name}\n\nВведите стоимость услуги (только число, например: 500):"
    )
    await state.set_state(AdminStates.add_service_price)


@dp.message(AdminStates.add_service_price)
async def admin_add_service_price(message: Message, state: FSMContext):
    """Получение стоимости услуги"""
    try:
        price = int(message.text.strip())
        if price <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Пожалуйста, введите корректную стоимость (целое положительное число).")
        return
    
    await state.update_data(service_price=price)
    data = await state.get_data()
    await message.answer(
        f"🛠️ Название: {data['service_name']}\n"
        f"💰 Стоимость: {price}₽\n\n"
        f"Введите длительность услуги в минутах (например: 30, 60, 90):"
    )
    await state.set_state(AdminStates.add_service_duration)


@dp.message(AdminStates.add_service_duration)
async def admin_add_service_duration(message: Message, state: FSMContext):
    """Получение длительности услуги"""
    try:
        duration = int(message.text.strip())
        if duration <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Пожалуйста, введите корректную длительность (целое положительное число).")
        return
    
    await state.update_data(service_duration=duration)
    data = await state.get_data()
    await message.answer(
        f"🛠️ Название: {data['service_name']}\n"
        f"💰 Стоимость: {data['service_price']}₽\n"
        f"⏱ Длительность: {duration} мин\n\n"
        f"Введите описание услуги (или отправьте '-' чтобы пропустить):"
    )
    await state.set_state(AdminStates.add_service_description)


@dp.message(AdminStates.add_service_description)
async def admin_add_service_description(message: Message, state: FSMContext):
    """Получение описания и создание услуги"""
    description = message.text.strip()
    if description == "-":
        description = None
    
    data = await state.get_data()
    
    # Получаем business_id
    try:
        client_data = await get_client_profile(message.from_user.id, message.from_user.first_name)
        business_id = client_data["client"]["business_id"]
    except Exception as e:
        await message.answer(f"❌ Ошибка получения данных бизнеса: {str(e)}")
        await state.clear()
        return
    
    # Создаем услугу
    try:
        service_data = {
            "name": data["service_name"],
            "price": data["service_price"],
            "duration_minutes": data["service_duration"],
            "description": description,
            "business_id": business_id
        }
        result = await api_request("POST", "/admin/service/", service_data)
        
        await message.answer(
            f"✅ Услуга успешно добавлена!\n\n"
            f"🛠️ Название: {data['service_name']}\n"
            f"💰 Стоимость: {data['service_price']}₽\n"
            f"⏱ Длительность: {data['service_duration']} мин"
        )
        await state.clear()
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного.")
        else:
            await message.answer(f"❌ Ошибка при создании услуги: {str(e)}")
        await state.clear()


@dp.callback_query(F.data == "admin_delete_service")
async def admin_delete_service_start(callback: CallbackQuery):
    """Выбор услуги для удаления"""
    await callback.answer()
    try:
        services = await api_request("GET", "/admin/services/")
    except Exception as e:
        await callback.message.edit_text(f"❌ Ошибка: {str(e)}")
        return
    
    if not services:
        await callback.message.edit_text("У вас нет услуг для удаления.")
        return
    
    buttons = []
    for service in services:
        buttons.append([InlineKeyboardButton(
            text=f"{service['name']} - {service['price']}₽",
            callback_data=f"delete_service_{service['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="< Назад", callback_data="admin_manage_services")])
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🗑 <b>Удаление услуги</b>\n\nВыберите услугу для удаления:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("delete_service_"))
async def admin_delete_service_confirm(callback: CallbackQuery):
    """Удаление услуги"""
    await callback.answer()
    service_id = int(callback.data.split("_")[2])
    
    try:
        client_data = await get_client_profile(callback.from_user.id, callback.from_user.first_name)
        business_id = client_data["client"]["business_id"]
        
        await api_request("DELETE", f"/admin/service/{service_id}?business_id={business_id}")
        await callback.message.edit_text("✅ Услуга успешно удалена!")
        
        # Возвращаемся в меню управления услугами через 2 секунды
        await asyncio.sleep(2)
        from bot.handlers.admin import admin_manage_services
        await admin_manage_services(callback)
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.")
        else:
            await callback.message.edit_text(f"❌ Ошибка при удалении: {str(e)}")