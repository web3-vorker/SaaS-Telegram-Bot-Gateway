# Хендлеры управления услугами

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


# ========== УПРАВЛЕНИЕ УСЛУГАМИ ==========

@dp.callback_query(F.data == "admin_add_service")
async def admin_add_service_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления услуги"""
    await callback.answer()
    await callback.message.edit_text(
        "🛠️ <b>Новая услуга · Шаг 1 из 4</b>\n\nВведите название услуги:",
        parse_mode="HTML"
    )
    await state.set_state(AdminStates.add_service_name)


@dp.message(AdminStates.add_service_name)
async def admin_add_service_name(message: Message, state: FSMContext):
    """Получение названия услуги"""
    service_name = message.text.strip()
    if not service_name:
        await message.answer("Название не может быть пустым. Введите название услуги:")
        return

    await state.update_data(service_name=service_name)
    await message.answer(
        f"🛠️ <b>Новая услуга · Шаг 2 из 4</b>\n\n"
        f"✅ Название: {service_name}\n\n"
        f"Введите стоимость в рублях (только число, например: 500):",
        parse_mode="HTML"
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
        await message.answer("❌ Введите стоимость целым положительным числом, например: 500")
        return

    await state.update_data(service_price=price)
    data = await state.get_data()
    await message.answer(
        f"🛠️ <b>Новая услуга · Шаг 3 из 4</b>\n\n"
        f"✅ Название: {data['service_name']}\n"
        f"✅ Стоимость: {price}₽\n\n"
        f"Введите длительность услуги в минутах (например: 30, 60, 90):",
        parse_mode="HTML"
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
        await message.answer("❌ Введите длительность целым положительным числом, например: 60")
        return

    await state.update_data(service_duration=duration)
    data = await state.get_data()
    await message.answer(
        f"🛠️ <b>Новая услуга · Шаг 4 из 4</b>\n\n"
        f"✅ Название: {data['service_name']}\n"
        f"✅ Стоимость: {data['service_price']}₽\n"
        f"✅ Длительность: {duration} мин\n\n"
        f"Добавьте короткое описание услуги (или отправьте «-», чтобы пропустить):",
        parse_mode="HTML"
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
        await message.answer(friendly_error_text("Не получилось определить ваш бизнес"), parse_mode="HTML")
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

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔗 Привязать к сотруднику", callback_data="admin_assign_services")],
            [InlineKeyboardButton(text="🔙 К услугам", callback_data="admin_manage_services")]
        ])

        await message.answer(
            f"✅ <b>Готово! Услуга добавлена</b>\n\n"
            f"🛠️ {data['service_name']}\n"
            f"💰 {data['service_price']}₽ · ⏱ {data['service_duration']} мин\n\n"
            f"Теперь можно привязать её к сотрудникам, чтобы клиенты "
            f"могли на неё записаться.",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
        await state.clear()
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await message.answer("⏳ Слишком много запросов. Подождите немного.")
        else:
            await message.answer(friendly_error_text("Не получилось создать услугу"), parse_mode="HTML")
        await state.clear()


@dp.callback_query(F.data == "admin_delete_service")
async def admin_delete_service_start(callback: CallbackQuery):
    """Выбор услуги для удаления"""
    await callback.answer()
    try:
        services = await api_request("GET", "/admin/services/")
    except Exception as e:
        await callback.message.edit_text(friendly_error_text("Не получилось загрузить услуги"), parse_mode="HTML")
        return

    if not services:
        await callback.message.edit_text(
            "🛠️ <b>Удаление услуги</b>\n\nУ вас пока нет услуг.",
            parse_mode="HTML"
        )
        return

    buttons = []
    for service in services:
        buttons.append([InlineKeyboardButton(
            text=f"{service['name']} · {service['price']}₽",
            callback_data=f"delete_service_{service['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="admin_manage_services")])

    keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await callback.message.edit_text(
        "🗑 <b>Удаление услуги</b>\n\nКакую услугу удалить?",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("delete_service_"))
async def admin_delete_service_confirm_screen(callback: CallbackQuery):
    """Показать подтверждение перед удалением услуги"""
    await callback.answer()
    service_id = int(callback.data.split("_")[2])

    try:
        services = await api_request("GET", "/admin/services/")
        service = next((s for s in services if s["id"] == service_id), None)
    except Exception:
        service = None

    if not service:
        await callback.message.edit_text(
            friendly_error_text("Эта услуга уже не существует"),
            parse_mode="HTML"
        )
        return

    text = (
        "⚠️ <b>Удалить услугу?</b>\n\n"
        f"🛠️ {service['name']}\n"
        f"💰 {service['price']}₽ · ⏱ {service['duration_minutes']} мин\n\n"
        "Это действие нельзя отменить. Уже существующие записи "
        "на эту услугу не пострадают."
    )

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"delete_service_confirmed_{service_id}")],
        [InlineKeyboardButton(text="↩️ Отмена", callback_data="admin_manage_services")],
    ])

    await callback.message.edit_text(text, reply_markup=keyboard, parse_mode="HTML")


@dp.callback_query(F.data.startswith("delete_service_confirmed_"))
async def admin_delete_service_confirm(callback: CallbackQuery):
    """Удаление услуги после подтверждения"""
    await callback.answer()
    service_id = int(callback.data.split("_")[3])

    try:
        client_data = await get_client_profile(callback.from_user.id, callback.from_user.first_name)
        business_id = client_data["client"]["business_id"]

        await api_request("DELETE", f"/admin/service/{service_id}?business_id={business_id}")

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 К услугам", callback_data="admin_manage_services")]
        ])
        await callback.message.edit_text(
            "✅ <b>Услуга удалена</b>",
            reply_markup=keyboard,
            parse_mode="HTML"
        )
    except Exception as e:
        if "RATE_LIMIT" in str(e):
            await callback.message.edit_text("⏳ Слишком много запросов. Подождите немного.")
        else:
            await callback.message.edit_text(friendly_error_text("Не получилось удалить услугу"), parse_mode="HTML")