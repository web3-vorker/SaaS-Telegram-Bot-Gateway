# Хендлеры управления услугами
#
# Здесь только логика (API, состояния FSM). Вся визуальная часть — в bot.ui.

from aiogram import F
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.init_bot import dp
from bot.states import AdminStates
from bot.ui import admin as ui
from bot.ui.core import (
    Screen,
    api_error_screen,
    failure_screen,
    flow_reply,
    keyboard,
    nav,
    show,
)
from bot.utils import api_request
from bot.utils.api import (
    APIRequestError,
    SubscriptionInactiveError,
    api_upload_media,
    get_client_profile,
)
from bot.utils.logger import logger
from bot.utils.media import download_telegram_photo


def _back():
    return keyboard(nav(back="admin_manage_services", back_label="‹ К услугам"))


async def _service_card_screen(service_id: int, missing_message: str) -> Screen:
    services = await api_request("GET", "/admin/services/")
    service = next(
        (
            item
            for item in services
            if isinstance(item, dict) and item.get("id") == service_id
        ),
        None,
    )
    if service is None:
        return failure_screen(missing_message, _back())
    staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")
    return ui.admin_service_detail(service, staffs or [])


# ========== УПРАВЛЕНИЕ УСЛУГАМИ ==========

@dp.callback_query(F.data == "admin_add_service")
async def admin_add_service_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления услуги"""
    await callback.answer()
    await state.clear()
    await state.update_data(ui_msg_id=callback.message.message_id)
    await show(callback.message, ui.ask_service_name())
    await state.set_state(AdminStates.add_service_name)


@dp.message(AdminStates.add_service_name)
async def admin_add_service_name(message: Message, state: FSMContext):
    """Получение названия услуги"""
    service_name = (message.text or "").strip()
    if not service_name:
        await flow_reply(message, state, ui.ask_service_name(error="Название не может быть пустым"))
        return

    await state.update_data(service_name=service_name)
    await flow_reply(message, state, ui.ask_service_price(service_name))
    await state.set_state(AdminStates.add_service_price)


@dp.message(AdminStates.add_service_price)
async def admin_add_service_price(message: Message, state: FSMContext):
    """Получение стоимости услуги"""
    data = await state.get_data()
    try:
        price = int((message.text or "").strip())
        if price <= 0:
            raise ValueError
    except ValueError:
        await flow_reply(message, state, ui.ask_service_price(
            data.get("service_name", ""), error="Введите стоимость целым положительным числом, например: 500",
        ))
        return

    await state.update_data(service_price=price)
    await flow_reply(message, state, ui.ask_service_duration(data.get("service_name", ""), price))
    await state.set_state(AdminStates.add_service_duration)


async def _accept_duration(state: FSMContext, duration: int) -> Screen:
    await state.update_data(service_duration=duration)
    data = await state.get_data()
    await state.set_state(AdminStates.add_service_description)
    return ui.ask_service_description(data["service_name"], data["service_price"], duration)


@dp.message(AdminStates.add_service_duration)
async def admin_add_service_duration(message: Message, state: FSMContext):
    """Получение длительности услуги"""
    data = await state.get_data()
    try:
        duration = int((message.text or "").strip())
        if duration <= 0:
            raise ValueError
    except ValueError:
        await flow_reply(message, state, ui.ask_service_duration(
            data.get("service_name", ""), data.get("service_price"),
            error="Введите длительность целым положительным числом, например: 60",
        ))
        return

    await flow_reply(message, state, await _accept_duration(state, duration))


@dp.callback_query(F.data.startswith("svc_dur:"))
async def admin_service_duration_preset(callback: CallbackQuery, state: FSMContext):
    """Быстрый выбор длительности кнопкой"""
    data = await state.get_data()
    if await state.get_state() != AdminStates.add_service_duration.state or "service_name" not in data:
        await callback.answer("Эта кнопка больше не активна")
        return
    await callback.answer()
    await show(callback.message, await _accept_duration(state, int(callback.data.split(":")[1])))


async def _create_service(user, state: FSMContext, description: str | None) -> tuple[Screen, bool]:
    """Создать услугу и перейти к необязательной загрузке фотографии."""
    data = await state.get_data()

    # Получаем business_id
    try:
        client_data = await get_client_profile(user.id, user.first_name, user.username)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        return api_error_screen(exc, "Не получилось определить ваш бизнес", _back()), False
    client = client_data.get("client") if isinstance(client_data, dict) else None
    business_id = client.get("business_id") if isinstance(client, dict) else None
    if business_id is None:
        return failure_screen("Не получилось определить ваш бизнес", _back()), False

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
        if not isinstance(result, dict) or not result.get("id"):
            return failure_screen("API не вернул идентификатор услуги", _back()), False
        await state.update_data(service_id=result["id"], service_description=description)
        await state.set_state(AdminStates.add_service_photo)
        return ui.ask_service_photo(data["service_name"]), True
    except KeyError:
        return failure_screen("Данные потерялись, начните заново", _back()), False
    except APIRequestError as e:
        return api_error_screen(e, "Не получилось создать услугу", _back()), False


@dp.message(AdminStates.add_service_description)
async def admin_add_service_description(message: Message, state: FSMContext):
    """Получение описания и создание услуги"""
    description = (message.text or "").strip()
    if description == "-":
        description = None

    screen, waiting_for_photo = await _create_service(message.from_user, state, description)
    await flow_reply(message, state, screen)
    if not waiting_for_photo:
        await state.clear()


@dp.callback_query(F.data == "skip_service_description")
async def admin_skip_service_description(callback: CallbackQuery, state: FSMContext):
    """Создать услугу без описания"""
    if await state.get_state() != AdminStates.add_service_description.state:
        await callback.answer("Эта кнопка больше не активна")
        return
    await callback.answer()
    screen, waiting_for_photo = await _create_service(callback.from_user, state, None)
    await show(callback.message, screen)
    if not waiting_for_photo:
        await state.clear()


@dp.message(AdminStates.add_service_photo)
async def admin_upload_service_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    try:
        content, filename, content_type = await download_telegram_photo(message)
    except (ValueError, RuntimeError, TelegramAPIError) as exc:
        logger.warning("service_photo_download_failed", error=str(exc))
        message_text = str(exc) if isinstance(exc, ValueError) else "Не удалось скачать фотографию из Telegram."
        await flow_reply(message, state, ui.ask_service_photo(data.get("service_name", ""), message_text))
        return

    try:
        await api_upload_media(
            f"/admin/services/{data['service_id']}/photo",
            content,
            filename,
            content_type,
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        logger.error("service_photo_upload_failed", service_id=data.get("service_id"), error=str(exc))
        await flow_reply(
            message,
            state,
            ui.ask_service_photo(data.get("service_name", ""), "Не удалось загрузить фотографию. Попробуйте ещё раз или пропустите."),
        )
        return

    await flow_reply(
        message,
        state,
        ui.service_added(
            data["service_name"],
            data["service_price"],
            data["service_duration"],
        ),
    )
    await state.clear()


@dp.callback_query(F.data == "skip_service_photo")
async def admin_skip_service_photo(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.add_service_photo.state:
        await callback.answer("Эта кнопка больше не активна")
        return
    await callback.answer()
    data = await state.get_data()
    await show(
        callback.message,
        ui.service_added(
            data["service_name"],
            data["service_price"],
            data["service_duration"],
        ),
    )
    await state.clear()


@dp.callback_query(F.data == "admin_manage_service_photos")
async def admin_manage_service_photos(callback: CallbackQuery):
    await callback.answer()
    try:
        services = await api_request("GET", "/admin/services/")
    except APIRequestError as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить услуги", _back()))
        return
    if not services:
        await show(callback.message, ui.service_empty("Фотографии услуг", "У вас пока нет услуг."))
        return
    await show(callback.message, ui.service_photo_list(services))


@dp.callback_query(F.data.regexp(r"^manage_service_photo:\d+$"))
async def admin_show_service_photo(callback: CallbackQuery):
    await callback.answer()
    service_id = int(callback.data.split(":")[1])
    try:
        services = await api_request("GET", "/admin/services/")
        service = next((item for item in services if item.get("id") == service_id), None)
        if service:
            staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")
        else:
            staffs = []
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить услугу", _back()))
        return
    if not service:
        await show(callback.message, failure_screen("Эта услуга уже не существует", _back()))
        return
    await show(callback.message, ui.admin_service_detail(service, staffs or []))


@dp.callback_query(F.data.regexp(r"^replace_service_photo:\d+$"))
async def admin_replace_service_photo_start(
    callback: CallbackQuery, state: FSMContext
):
    await callback.answer()
    service_id = int(callback.data.split(":")[1])
    try:
        services = await api_request("GET", "/admin/services/")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось загрузить услугу", _back()),
        )
        return

    service = next(
        (
            item
            for item in services
            if isinstance(item, dict) and item.get("id") == service_id
        ),
        None,
    )
    if service is None:
        await show(callback.message, failure_screen("Эта услуга уже не существует", _back()))
        return

    await state.clear()
    await state.update_data(
        service_id=service_id,
        service_photo_record=service,
        ui_msg_id=callback.message.message_id,
        ui_msg_is_photo=bool(getattr(callback.message, "photo", None)),
    )
    await state.set_state(AdminStates.update_service_photo)
    await show(callback.message, ui.replace_service_photo_prompt(service))


@dp.message(AdminStates.update_service_photo)
async def admin_upload_replacement_service_photo(
    message: Message, state: FSMContext
):
    data = await state.get_data()
    service = data["service_photo_record"]
    try:
        content, filename, content_type = await download_telegram_photo(message)
    except (ValueError, RuntimeError, TelegramAPIError) as exc:
        logger.warning("service_photo_download_failed", error=str(exc))
        message_text = (
            str(exc)
            if isinstance(exc, ValueError)
            else "Не удалось скачать фотографию из Telegram."
        )
        await flow_reply(
            message,
            state,
            ui.replace_service_photo_prompt(service, message_text),
        )
        return

    try:
        await api_upload_media(
            f"/admin/services/{data['service_id']}/photo",
            content,
            filename,
            content_type,
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        logger.error(
            "service_photo_upload_failed",
            service_id=data.get("service_id"),
            error=str(exc),
        )
        await flow_reply(
            message,
            state,
            ui.replace_service_photo_prompt(
                service,
                "Не удалось заменить фотографию. Старое фото сохранено — попробуйте ещё раз.",
            ),
        )
        return

    try:
        screen = await _service_card_screen(
            data["service_id"], "Услуга не найдена после обновления фото"
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        screen = api_error_screen(
            exc,
            "Фотография обновлена, но карточку услуги загрузить не получилось",
            _back(),
        )
    await flow_reply(message, state, screen)
    await state.clear()


@dp.callback_query(F.data.regexp(r"^cancel_service_photo_update:\d+$"))
async def admin_cancel_service_photo_update(
    callback: CallbackQuery, state: FSMContext
):
    await callback.answer()
    service_id = int(callback.data.split(":")[1])
    await state.clear()
    try:
        screen = await _service_card_screen(
            service_id, "Эта услуга уже не существует"
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        screen = api_error_screen(exc, "Не получилось загрузить услугу", _back())
    await show(callback.message, screen)


@dp.callback_query(F.data.regexp(r"^admin_service_card:\d+$"))
async def admin_show_service_card(callback: CallbackQuery):
    await callback.answer()
    service_id = int(callback.data.split(":")[1])
    try:
        services = await api_request("GET", "/admin/services/")
        service = next((item for item in services if item.get("id") == service_id), None)
        if service is None:
            await show(callback.message, failure_screen("Эта услуга уже не существует", _back()))
            return
        staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить карточку услуги", _back()))
        return
    await show(callback.message, ui.admin_service_detail(service, staffs or []))


@dp.callback_query(F.data.regexp(r"^edit_service_field:\d+:(name|price|duration_minutes|description)$"))
async def admin_edit_service_start(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    _, raw_service_id, field = callback.data.split(":")
    service_id = int(raw_service_id)
    try:
        services = await api_request("GET", "/admin/services/")
        service = next(
            (item for item in services if item.get("id") == service_id),
            None,
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось загрузить услугу", _back()),
        )
        return
    if service is None:
        await show(callback.message, failure_screen("Эта услуга уже не существует", _back()))
        return

    await state.clear()
    await state.update_data(
        ui_msg_id=callback.message.message_id,
        edit_service_id=service_id,
        edit_service_field=field,
        edit_service_record=service,
    )
    await show(callback.message, ui.ask_service_edit(service, field))
    await state.set_state(AdminStates.edit_service_field)


@dp.message(AdminStates.edit_service_field)
async def admin_edit_service_value(message: Message, state: FSMContext):
    data = await state.get_data()
    service_id = data.get("edit_service_id")
    field = data.get("edit_service_field")
    service = data.get("edit_service_record") or {"id": service_id, "name": "Услуга"}
    raw_value = (message.text or "").strip()
    updates: dict
    if field == "name":
        if not 1 <= len(raw_value) <= 120:
            await flow_reply(
                message, state,
                ui.ask_service_edit(service, field, "Название должно содержать от 1 до 120 символов."),
            )
            return
        updates = {"name": raw_value}
    elif field == "price":
        try:
            price = int(raw_value)
            if price < 0:
                raise ValueError
        except ValueError:
            await flow_reply(
                message, state,
                ui.ask_service_edit(service, field, "Введите целое число, не меньше 0."),
            )
            return
        updates = {"price": price}
    elif field == "duration_minutes":
        try:
            duration = int(raw_value)
            if not 1 <= duration <= 1440:
                raise ValueError
        except ValueError:
            await flow_reply(
                message, state,
                ui.ask_service_edit(service, field, "Введите целое число от 1 до 1440."),
            )
            return
        updates = {"duration_minutes": duration}
    elif field == "description":
        if len(raw_value) > 2000:
            await flow_reply(
                message, state,
                ui.ask_service_edit(service, field, "Описание не должно превышать 2000 символов."),
            )
            return
        updates = {"description": None if raw_value == "-" else raw_value}
    else:
        await state.clear()
        await flow_reply(message, failure_screen("Не удалось определить поле услуги", _back()))
        return

    try:
        await api_request("PATCH", f"/admin/service/{service_id}", updates)
        services = await api_request("GET", "/admin/services/")
        service = next(
            (item for item in services if item.get("id") == service_id),
            None,
        )
        if service is None:
            await state.clear()
            await flow_reply(
                message, failure_screen("Услуга больше не найдена", _back()),
            )
            return
        staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")
        await state.clear()
        await flow_reply(message, ui.admin_service_detail(service, staffs or []))
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await flow_reply(
            message,
            state,
            api_error_screen(exc, "Не получилось обновить услугу", _back()),
        )


@dp.callback_query(F.data.regexp(r"^delete_service_photo:\d+$"))
async def admin_delete_service_photo(callback: CallbackQuery):
    await callback.answer()
    service_id = int(callback.data.split(":")[1])
    try:
        await api_request("DELETE", f"/admin/services/{service_id}/photo")
        services = await api_request("GET", "/admin/services/")
        service = next((item for item in services if item.get("id") == service_id), None)
        if service is None:
            await show(callback.message, failure_screen("Услуга не найдена после удаления фото", _back()))
            return
        staffs = await api_request("GET", f"/api/v1/services/{service_id}/staffs/")
        await show(callback.message, ui.admin_service_detail(service, staffs or []))
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось удалить фотографию услуги", _back()))


@dp.callback_query(F.data == "admin_delete_service")
async def admin_delete_service_start(callback: CallbackQuery):
    """Выбор услуги для удаления"""
    await callback.answer()
    try:
        services = await api_request("GET", "/admin/services/")
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить услуги", _back()))
        return

    if not services:
        await show(callback.message, ui.service_empty("Удаление услуги", "У вас пока нет услуг."))
        return

    await show(callback.message, ui.service_delete_list(services))


@dp.callback_query(F.data.regexp(r"^delete_service_\d+$"))
async def admin_delete_service_confirm_screen(callback: CallbackQuery):
    """Показать подтверждение перед удалением услуги"""
    await callback.answer()
    service_id = int(callback.data.split("_")[2])

    try:
        services = await api_request("GET", "/admin/services/")
        service = next((s for s in services if s["id"] == service_id), None)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить услугу", _back()))
        return

    if not service:
        await show(callback.message, failure_screen("Эта услуга уже не существует", _back()))
        return

    await show(
        callback.message,
        ui.service_delete_confirm(service, back=f"admin_service_card:{service_id}"),
    )


@dp.callback_query(F.data.startswith("delete_service_confirmed_"))
async def admin_delete_service_confirm(callback: CallbackQuery):
    """Удаление услуги после подтверждения"""
    await callback.answer()
    service_id = int(callback.data.split("_")[3])

    try:
        client_data = await get_client_profile(
            callback.from_user.id,
            callback.from_user.first_name,
            callback.from_user.username,
        )
        business_id = client_data["client"]["business_id"]

        await api_request("DELETE", f"/admin/service/{service_id}?business_id={business_id}")
        await show(callback.message, ui.service_deleted())
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось удалить услугу", _back()))
