# Хендлеры управления сотрудниками
#
# Здесь только логика (API, состояния FSM). Вся визуальная часть — в bot.ui.

from datetime import date, datetime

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
    local_now,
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
from bot.utils.context import current_owner_tg_id
from bot.utils.logger import logger
from bot.utils.media import download_telegram_photo


def _back():
    return keyboard(nav(back="admin_manage_staffs", back_label="‹ К сотрудникам"))


async def _assigned_service_ids(services: list[dict], staff_id: int) -> list[int]:
    assigned = []
    for service in services:
        staffs = await api_request("GET", f"/api/v1/services/{service['id']}/staffs/")
        if any(staff.get("id") == staff_id for staff in (staffs or [])):
            assigned.append(service["id"])
    return assigned


async def _services_for_staff(staff_id: int) -> list[dict]:
    services = await api_request("GET", "/admin/services/")
    assigned_ids = await _assigned_service_ids(services, staff_id)
    return [service for service in services if service["id"] in assigned_ids]


async def _staff_card_screen(staff_id: int, missing_message: str) -> Screen:
    staffs = await api_request("GET", "/admin/staffs/")
    staff = next((item for item in staffs if item.get("id") == staff_id), None)
    if staff is None:
        return failure_screen(missing_message, _back())
    services = await _services_for_staff(staff_id)
    return ui.admin_staff_detail(staff, services)


async def _show_staff_card(message, staff_id: int, missing_message: str) -> None:
    await show(message, await _staff_card_screen(staff_id, missing_message))


def _is_owner_update(user, chat) -> bool:
    owner_tg_id = current_owner_tg_id.get()
    return (
        owner_tg_id is not None
        and user.id == owner_tg_id
        and chat.type == "private"
        and chat.id == owner_tg_id
    )


async def _owner_callback_allowed(callback: CallbackQuery) -> bool:
    chat = callback.message.chat if callback.message else None
    if chat is None or not _is_owner_update(callback.from_user, chat):
        await callback.answer("Раздел доступен только владельцу бизнеса.", show_alert=True)
        return False
    await callback.answer()
    return True


def _parse_leave_date(value: str) -> date | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    return None


def _valid_deactivation_preview(
    preview: object,
    *,
    staff_id: int,
    inactive_from: str,
    inactive_until: str | None,
    permanent: bool,
) -> bool:
    if not isinstance(preview, dict):
        return False
    if (
        type(preview.get("staff_id")) is not int
        or preview["staff_id"] != staff_id
        or "inactive_until" not in preview
        or preview.get("inactive_from") != inactive_from
        or preview.get("inactive_until") != inactive_until
        or preview.get("permanent") is not permanent
        or not isinstance(preview.get("name"), str)
        or not isinstance(preview.get("appointments"), list)
        or not isinstance(preview.get("services_to_deactivate"), list)
    ):
        return False
    for appointment in preview["appointments"]:
        if not isinstance(appointment, dict) or any(
            type(appointment.get(key)) is not int or appointment[key] <= 0
            for key in ("id", "client_id", "client_tg_id", "service_id")
        ) or any(
            not isinstance(appointment.get(key), str) or not appointment[key].strip()
            for key in ("client_name", "service_name", "start_time")
        ):
            return False
    return all(
        isinstance(service, dict)
        and type(service.get("id")) is int
        and service["id"] > 0
        and isinstance(service.get("name"), str)
        and bool(service["name"].strip())
        for service in preview["services_to_deactivate"]
    )


async def _get_deactivation_preview(
    staff_id: int,
    *,
    inactive_from: date,
    inactive_until: date | None,
    permanent: bool,
) -> dict:
    if type(staff_id) is not int or staff_id <= 0:
        raise APIRequestError("API_ERROR", "Staff identifier is invalid")
    params = {
        "inactive_from": inactive_from.isoformat(),
        "permanent": "true" if permanent else "false",
    }
    if inactive_until is not None:
        params["inactive_until"] = inactive_until.isoformat()
    preview = await api_request(
        "GET",
        f"/admin/staffs/{staff_id}/deactivation-preview/",
        params=params,
    )
    if not _valid_deactivation_preview(
        preview,
        staff_id=staff_id,
        inactive_from=params["inactive_from"],
        inactive_until=params.get("inactive_until"),
        permanent=permanent,
    ):
        raise APIRequestError("API_ERROR", "Staff deactivation preview response is invalid")
    return preview


def _preview_changed(previous: dict, current: dict) -> bool:
    return (
        {item["id"] for item in previous["appointments"]}
        != {item["id"] for item in current["appointments"]}
        or {item["id"] for item in previous["services_to_deactivate"]}
        != {item["id"] for item in current["services_to_deactivate"]}
    )


def _response_count(value) -> int | None:
    if isinstance(value, list):
        return len(value)
    if type(value) is int and value >= 0:
        return value
    return None


# ========== УПРАВЛЕНИЕ СОТРУДНИКАМИ ==========

@dp.callback_query(F.data == "admin_add_staff")
async def admin_add_staff_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления сотрудника"""
    await callback.answer()
    await state.clear()
    await state.update_data(ui_msg_id=callback.message.message_id)
    await show(callback.message, ui.ask_staff_name())
    await state.set_state(AdminStates.add_staff_name)


@dp.message(AdminStates.add_staff_name)
async def admin_add_staff_name(message: Message, state: FSMContext):
    """Получение имени сотрудника"""
    staff_name = (message.text or "").strip()
    if not staff_name:
        await flow_reply(message, state, ui.ask_staff_name(error="Имя не может быть пустым"))
        return

    await state.update_data(staff_name=staff_name)
    await flow_reply(message, state, ui.ask_staff_role(staff_name))
    await state.set_state(AdminStates.add_staff_role)


@dp.message(AdminStates.add_staff_role)
async def admin_add_staff_role(message: Message, state: FSMContext):
    """Получение должности и переход к описанию сотрудника."""
    data = await state.get_data()
    staff_name = data.get("staff_name")

    staff_role = (message.text or "").strip()
    if not staff_role:
        await flow_reply(message, state, ui.ask_staff_role(staff_name or "", error="Должность не может быть пустой"))
        return

    await state.update_data(staff_role=staff_role)
    await flow_reply(message, state, ui.ask_staff_bio(staff_name, staff_role))
    await state.set_state(AdminStates.add_staff_bio)


async def _create_staff(user, state: FSMContext, bio: str | None) -> tuple[Screen, bool]:
    data = await state.get_data()
    try:
        client_data = await get_client_profile(user.id, user.first_name, user.username)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        return api_error_screen(exc, "Не получилось определить ваш бизнес", _back()), False
    client = client_data.get("client") if isinstance(client_data, dict) else None
    business_id = client.get("business_id") if isinstance(client, dict) else None
    if business_id is None:
        return failure_screen("Не получилось определить ваш бизнес", _back()), False

    try:
        result = await api_request("POST", "/admin/staff/", {
            "name": data["staff_name"],
            "role": data["staff_role"],
            "bio": bio,
            "business_id": business_id,
        })
        if not isinstance(result, dict) or not result.get("id"):
            return failure_screen("API не вернул идентификатор сотрудника", _back()), False
        await state.update_data(staff_id=result["id"], staff_bio=bio)
        await state.set_state(AdminStates.add_staff_photo)
        return ui.ask_staff_photo(data["staff_name"]), True
    except APIRequestError as exc:
        return api_error_screen(exc, "Не получилось создать сотрудника", _back()), False


@dp.message(AdminStates.add_staff_bio)
async def admin_add_staff_bio(message: Message, state: FSMContext):
    if message.text is None:
        data = await state.get_data()
        await flow_reply(
            message,
            state,
            ui.ask_staff_bio(
                data.get("staff_name", ""),
                data.get("staff_role", ""),
                "Введите описание текстом или нажмите «Пропустить».",
            ),
        )
        return
    bio = message.text.strip()
    if bio == "-":
        bio = ""
    screen, waiting_for_photo = await _create_staff(
        message.from_user, state, bio or None,
    )
    await flow_reply(message, state, screen)
    if not waiting_for_photo:
        await state.clear()


@dp.callback_query(F.data == "skip_staff_bio")
async def admin_skip_staff_bio(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.add_staff_bio.state:
        await callback.answer("Эта кнопка больше не активна")
        return
    await callback.answer()
    screen, waiting_for_photo = await _create_staff(callback.from_user, state, None)
    await show(callback.message, screen)
    if not waiting_for_photo:
        await state.clear()


@dp.message(AdminStates.add_staff_photo)
async def admin_upload_staff_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    try:
        content, filename, content_type = await download_telegram_photo(message)
    except (ValueError, RuntimeError, TelegramAPIError) as exc:
        logger.warning("staff_photo_download_failed", error=str(exc))
        message_text = str(exc) if isinstance(exc, ValueError) else "Не удалось скачать фотографию из Telegram."
        await flow_reply(message, state, ui.ask_staff_photo(data.get("staff_name", ""), message_text))
        return

    try:
        await api_upload_media(
            f"/admin/staffs/{data['staff_id']}/photo",
            content,
            filename,
            content_type,
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        logger.error("staff_photo_upload_failed", staff_id=data.get("staff_id"), error=str(exc))
        await flow_reply(
            message,
            state,
            ui.ask_staff_photo(data.get("staff_name", ""), "Не удалось загрузить фотографию. Попробуйте ещё раз или пропустите."),
        )
        return

    await flow_reply(message, state, ui.staff_added(data["staff_name"], data["staff_role"]))
    await state.clear()


@dp.callback_query(F.data == "skip_staff_photo")
async def admin_skip_staff_photo(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.add_staff_photo.state:
        await callback.answer("Эта кнопка больше не активна")
        return
    await callback.answer()
    data = await state.get_data()
    await show(callback.message, ui.staff_added(data["staff_name"], data["staff_role"]))
    await state.clear()


@dp.callback_query(F.data == "admin_manage_staff_photos")
async def admin_manage_staff_photos(callback: CallbackQuery):
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except APIRequestError as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить сотрудников", _back()))
        return
    if not staffs:
        await show(callback.message, ui.staff_empty("Фотографии сотрудников", "У вас пока нет сотрудников."))
        return
    await show(callback.message, ui.staff_photo_list(staffs))


@dp.callback_query(F.data.regexp(r"^manage_staff_photo:\d+$"))
async def admin_show_staff_photo(callback: CallbackQuery):
    await callback.answer()
    staff_id = int(callback.data.split(":")[1])
    try:
        await _show_staff_card(callback.message, staff_id, "Этот сотрудник уже не существует")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить сотрудника", _back()))


@dp.callback_query(F.data.regexp(r"^replace_staff_photo:\d+$"))
async def admin_replace_staff_photo_start(
    callback: CallbackQuery, state: FSMContext
):
    await callback.answer()
    staff_id = int(callback.data.split(":")[1])
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось загрузить сотрудника", _back()),
        )
        return

    staff = next(
        (
            item
            for item in staffs
            if isinstance(item, dict) and item.get("id") == staff_id
        ),
        None,
    )
    if staff is None:
        await show(callback.message, failure_screen("Этот сотрудник уже не существует", _back()))
        return

    await state.clear()
    await state.update_data(
        staff_id=staff_id,
        staff_photo_record=staff,
        ui_msg_id=callback.message.message_id,
        ui_msg_is_photo=bool(getattr(callback.message, "photo", None)),
    )
    await state.set_state(AdminStates.update_staff_photo)
    await show(callback.message, ui.replace_staff_photo_prompt(staff))


@dp.message(AdminStates.update_staff_photo)
async def admin_upload_replacement_staff_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    staff = data["staff_photo_record"]
    try:
        content, filename, content_type = await download_telegram_photo(message)
    except (ValueError, RuntimeError, TelegramAPIError) as exc:
        logger.warning("staff_photo_download_failed", error=str(exc))
        message_text = (
            str(exc)
            if isinstance(exc, ValueError)
            else "Не удалось скачать фотографию из Telegram."
        )
        await flow_reply(message, state, ui.replace_staff_photo_prompt(staff, message_text))
        return

    try:
        await api_upload_media(
            f"/admin/staffs/{data['staff_id']}/photo",
            content,
            filename,
            content_type,
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        logger.error(
            "staff_photo_upload_failed",
            staff_id=data.get("staff_id"),
            error=str(exc),
        )
        await flow_reply(
            message,
            state,
            ui.replace_staff_photo_prompt(
                staff,
                "Не удалось заменить фотографию. Старое фото сохранено — попробуйте ещё раз.",
            ),
        )
        return

    try:
        screen = await _staff_card_screen(
            data["staff_id"], "Сотрудник не найден после обновления фото"
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        screen = api_error_screen(
            exc,
            "Фотография обновлена, но карточку сотрудника загрузить не получилось",
            _back(),
        )
    await flow_reply(message, state, screen)
    await state.clear()


@dp.callback_query(F.data.regexp(r"^cancel_staff_photo_update:\d+$"))
async def admin_cancel_staff_photo_update(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    staff_id = int(callback.data.split(":")[1])
    await state.clear()
    try:
        await _show_staff_card(
            callback.message, staff_id, "Этот сотрудник уже не существует"
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось загрузить сотрудника", _back()),
        )


@dp.callback_query(F.data.regexp(r"^admin_staff_card:\d+$"))
async def admin_show_staff_card(callback: CallbackQuery):
    await callback.answer()
    staff_id = int(callback.data.split(":")[1])
    try:
        await _show_staff_card(callback.message, staff_id, "Этот сотрудник уже не существует")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить карточку сотрудника", _back()))


async def _staff_for_deactivation(staff_id: int) -> dict | None:
    staffs = await api_request("GET", "/admin/staffs/")
    if not isinstance(staffs, list):
        raise APIRequestError("API_ERROR", "Staff list response is not a list")
    return next(
        (
            staff for staff in staffs
            if isinstance(staff, dict)
            and type(staff.get("id")) is int
            and staff["id"] == staff_id
        ),
        None,
    )


async def _show_staff_deactivation_preview(
    message,
    state: FSMContext,
    *,
    staff_id: int,
    inactive_from: date,
    inactive_until: date | None,
    permanent: bool,
) -> None:
    preview = await _get_deactivation_preview(
        staff_id,
        inactive_from=inactive_from,
        inactive_until=inactive_until,
        permanent=permanent,
    )
    await state.update_data(
        staff_deactivation_id=staff_id,
        staff_deactivation_from=inactive_from.isoformat(),
        staff_deactivation_until=inactive_until.isoformat() if inactive_until else None,
        staff_deactivation_permanent=permanent,
        staff_deactivation_preview=preview,
    )
    await show(message, ui.staff_deactivation_preview(preview, staff_id))


@dp.callback_query(F.data.regexp(r"^staff_leave_start:\d+$"))
async def admin_staff_leave_start(callback: CallbackQuery, state: FSMContext):
    if not await _owner_callback_allowed(callback):
        return
    staff_id = int(callback.data.split(":")[1])
    await state.clear()
    try:
        staff = await _staff_for_deactivation(staff_id)
        if staff is None:
            await show(callback.message, failure_screen("Этот сотрудник уже не существует", _back()))
            return
        if staff.get("is_active") is False or staff.get("inactive_from") is not None:
            await show(
                callback.message,
                failure_screen("Сотрудник уже неактивен. Сначала активируйте его.", _back()),
            )
            return
        await state.update_data(staff_deactivation_id=staff_id)
        await show(callback.message, ui.staff_leave_start(local_now().date()))
        await state.set_state(AdminStates.staff_leave_start)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось начать оформление отпуска", _back()))


@dp.callback_query(F.data.regexp(r"^staff_leave_from:\d{4}-\d{2}-\d{2}$"))
async def admin_staff_leave_from_callback(callback: CallbackQuery, state: FSMContext):
    if not await _owner_callback_allowed(callback):
        return
    if await state.get_state() != AdminStates.staff_leave_start.state:
        await show(callback.message, failure_screen("Этот выбор даты уже не активен", _back()))
        return
    selected = _parse_leave_date(callback.data.split(":", 1)[1])
    if selected is None or selected < local_now().date():
        await show(callback.message, ui.staff_leave_start(local_now().date(), "Выберите сегодняшнюю или будущую дату."))
        return
    await state.update_data(staff_deactivation_from=selected.isoformat())
    await show(callback.message, ui.staff_leave_end(selected, local_now().date()))
    await state.set_state(AdminStates.staff_leave_end)


@dp.message(AdminStates.staff_leave_start)
async def admin_staff_leave_from_message(message: Message, state: FSMContext):
    if not message.from_user or not _is_owner_update(message.from_user, message.chat):
        return
    selected = _parse_leave_date(message.text or "")
    today = local_now().date()
    if selected is None or selected < today:
        await flow_reply(
            message,
            state,
            ui.staff_leave_start(today, "Введите дату в формате ДД.ММ.ГГГГ или ГГГГ-ММ-ДД; дата не может быть в прошлом."),
        )
        return
    await state.update_data(staff_deactivation_from=selected.isoformat())
    await flow_reply(message, state, ui.staff_leave_end(selected, today))
    await state.set_state(AdminStates.staff_leave_end)


@dp.callback_query(F.data.regexp(r"^staff_leave_until:(?:\d{4}-\d{2}-\d{2}|none)$"))
async def admin_staff_leave_until_callback(callback: CallbackQuery, state: FSMContext):
    if not await _owner_callback_allowed(callback):
        return
    if await state.get_state() != AdminStates.staff_leave_end.state:
        await show(callback.message, failure_screen("Этот выбор даты уже не активен", _back()))
        return
    data = await state.get_data()
    inactive_from = _parse_leave_date(data.get("staff_deactivation_from", ""))
    raw_until = callback.data.split(":", 1)[1]
    inactive_until = None if raw_until == "none" else _parse_leave_date(raw_until)
    today = local_now().date()
    if (
        inactive_from is None
        or (raw_until != "none" and inactive_until is None)
        or (inactive_until is not None and inactive_until < inactive_from)
    ):
        start = inactive_from or today
        await show(
            callback.message,
            ui.staff_leave_end(start, today, "Дата окончания должна быть не раньше начала."),
        )
        return
    try:
        await _show_staff_deactivation_preview(
            callback.message,
            state,
            staff_id=data.get("staff_deactivation_id"),
            inactive_from=inactive_from,
            inactive_until=inactive_until,
            permanent=False,
        )
        await state.set_state(None)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось проверить влияние отпуска", _back()))


@dp.message(AdminStates.staff_leave_end)
async def admin_staff_leave_until_message(message: Message, state: FSMContext):
    if not message.from_user or not _is_owner_update(message.from_user, message.chat):
        return
    data = await state.get_data()
    inactive_from = _parse_leave_date(data.get("staff_deactivation_from", ""))
    inactive_until = _parse_leave_date(message.text or "")
    today = local_now().date()
    if (
        inactive_from is None
        or inactive_until is None
        or inactive_until < inactive_from
    ):
        await flow_reply(
            message,
            state,
            ui.staff_leave_end(
                inactive_from or today,
                today,
                "Введите дату окончания не раньше начала в формате ДД.ММ.ГГГГ или ГГГГ-ММ-ДД.",
            ),
        )
        return
    try:
        await _show_staff_deactivation_preview(
            message,
            state,
            staff_id=data.get("staff_deactivation_id"),
            inactive_from=inactive_from,
            inactive_until=inactive_until,
            permanent=False,
        )
        await state.set_state(None)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await flow_reply(message, state, api_error_screen(exc, "Не получилось проверить влияние отпуска", _back()))


@dp.callback_query(F.data.regexp(r"^staff_dismiss:\d+$"))
async def admin_staff_dismiss_preview(callback: CallbackQuery, state: FSMContext):
    if not await _owner_callback_allowed(callback):
        return
    staff_id = int(callback.data.split(":")[1])
    await state.clear()
    try:
        staff = await _staff_for_deactivation(staff_id)
        if staff is None:
            await show(callback.message, failure_screen("Этот сотрудник уже не существует", _back()))
            return
        if staff.get("is_active") is False or staff.get("inactive_from") is not None:
            await show(callback.message, failure_screen("Сотрудник уже неактивен.", _back()))
            return
        await _show_staff_deactivation_preview(
            callback.message,
            state,
            staff_id=staff_id,
            inactive_from=local_now().date(),
            inactive_until=None,
            permanent=True,
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось проверить увольнение", _back()))


@dp.callback_query(F.data.regexp(r"^staff_deactivate_confirm:\d+$"))
async def admin_staff_deactivate_confirm(callback: CallbackQuery, state: FSMContext):
    if not await _owner_callback_allowed(callback):
        return
    staff_id = int(callback.data.split(":")[1])
    data = await state.get_data()
    if (
        data.get("staff_deactivation_id") != staff_id
        or _parse_leave_date(data.get("staff_deactivation_from", "")) is None
        or type(data.get("staff_deactivation_permanent")) is not bool
        or not isinstance(data.get("staff_deactivation_preview"), dict)
    ):
        await show(callback.message, failure_screen("Предпросмотр устарел. Откройте карточку сотрудника и повторите.", _back()))
        await state.clear()
        return

    inactive_from = _parse_leave_date(data["staff_deactivation_from"])
    inactive_until = _parse_leave_date(data["staff_deactivation_until"]) if data.get("staff_deactivation_until") else None
    permanent = data["staff_deactivation_permanent"]
    try:
        latest = await _get_deactivation_preview(
            staff_id,
            inactive_from=inactive_from,
            inactive_until=inactive_until,
            permanent=permanent,
        )
        previous = data["staff_deactivation_preview"]
        if _preview_changed(previous, latest):
            await state.update_data(staff_deactivation_preview=latest)
            await show(callback.message, ui.staff_deactivation_preview(latest, staff_id))
            return
        result = await api_request(
            "POST",
            f"/admin/staffs/{staff_id}/deactivate/",
            {
                "inactive_from": inactive_from.isoformat(),
                "inactive_until": inactive_until.isoformat() if inactive_until else None,
                "permanent": permanent,
                "cancel_appointments": bool(latest["appointments"]),
            },
        )
        if not isinstance(result, dict):
            raise APIRequestError("API_ERROR", "Staff deactivation response is invalid")
        staff = result.get("staff")
        cancelled = _response_count(result.get("cancelled_appointments"))
        disabled = _response_count(result.get("disabled_services"))
        if (
            not isinstance(staff, dict)
            or type(staff.get("id")) is not int
            or staff.get("id") != staff_id
            or cancelled is None
            or disabled is None
        ):
            raise APIRequestError("API_ERROR", "Staff deactivation response is invalid")
        await state.clear()
        await show(
            callback.message,
            ui.staff_deactivation_done(
                staff.get("name") or latest["name"],
                cancelled,
                disabled,
                staff_id=staff_id,
                temporary=not permanent,
            ),
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось деактивировать сотрудника", _back()))


@dp.callback_query(F.data.regexp(r"^staff_activate:\d+$"))
async def admin_staff_activate(callback: CallbackQuery, state: FSMContext):
    if not await _owner_callback_allowed(callback):
        return
    staff_id = int(callback.data.split(":")[1])
    try:
        await state.clear()
        result = await api_request("POST", f"/admin/staffs/{staff_id}/activate/")
        if (
            not isinstance(result, dict)
            or not isinstance(result.get("staff"), dict)
            or type(result["staff"].get("id")) is not int
            or result["staff"].get("id") != staff_id
        ):
            raise APIRequestError("API_ERROR", "Staff activation response is invalid")
        reactivated = _response_count(result.get("reactivated_services"))
        if reactivated is None:
            raise APIRequestError("API_ERROR", "Staff activation response is invalid")
        await show(
            callback.message,
            ui.staff_activated(
                result["staff"].get("name") or "Сотрудник",
                reactivated,
                staff_id,
            ),
        )
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось активировать сотрудника", _back()))


@dp.callback_query(F.data.regexp(r"^edit_staff_field:\d+:(name|role|bio)$"))
async def admin_edit_staff_start(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    _, raw_staff_id, field = callback.data.split(":")
    staff_id = int(raw_staff_id)
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить сотрудника", _back()))
        return
    staff = next((item for item in staffs if item.get("id") == staff_id), None)
    if staff is None:
        await show(callback.message, failure_screen("Этот сотрудник уже не существует", _back()))
        return

    await state.clear()
    await state.update_data(
        ui_msg_id=callback.message.message_id,
        edit_staff_id=staff_id,
        edit_staff_field=field,
        edit_staff_record=staff,
    )
    await show(callback.message, ui.ask_staff_edit(staff, field))
    await state.set_state(AdminStates.edit_staff_field)


@dp.message(AdminStates.edit_staff_field)
async def admin_edit_staff_value(message: Message, state: FSMContext):
    data = await state.get_data()
    staff_id = data.get("edit_staff_id")
    field = data.get("edit_staff_field")
    staff = data.get("edit_staff_record") or {"id": staff_id, "name": "Сотрудник"}
    raw_value = (message.text or "").strip()

    if field in {"name", "role"}:
        if not 1 <= len(raw_value) <= 120:
            await flow_reply(
                message,
                state,
                ui.ask_staff_edit(staff, field, "Текст должен содержать от 1 до 120 символов."),
            )
            return
        updates = {field: raw_value}
    elif field == "bio":
        if len(raw_value) > 2000:
            await flow_reply(
                message,
                state,
                ui.ask_staff_edit(staff, field, "Описание не должно превышать 2000 символов."),
            )
            return
        updates = {"bio": None if raw_value == "-" else raw_value}
    else:
        await state.clear()
        await flow_reply(message, failure_screen("Не удалось определить поле сотрудника", _back()))
        return

    try:
        await api_request("PATCH", f"/admin/staff/{staff_id}", updates)
        screen = await _staff_card_screen(staff_id, "Сотрудник не найден после обновления")
        await flow_reply(message, state, screen)
        await state.clear()
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await flow_reply(
            message,
            state,
            api_error_screen(
                exc,
                "Не получилось обновить данные сотрудника",
                keyboard(nav(back=f"admin_staff_card:{staff_id}")),
            ),
        )


@dp.callback_query(F.data.regexp(r"^delete_staff_photo:\d+$"))
async def admin_delete_staff_photo(callback: CallbackQuery):
    await callback.answer()
    staff_id = int(callback.data.split(":")[1])
    try:
        await api_request("DELETE", f"/admin/staffs/{staff_id}/photo")
        await _show_staff_card(callback.message, staff_id, "Сотрудник не найден после удаления фото")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось удалить фотографию сотрудника", _back()))


@dp.callback_query(F.data == "admin_delete_staff")
async def admin_delete_staff_start(callback: CallbackQuery):
    """Выбор сотрудника для удаления"""
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить сотрудников", _back()))
        return

    if not staffs:
        await show(callback.message, ui.staff_empty("Удаление сотрудника", "У вас пока нет сотрудников."))
        return

    await show(callback.message, ui.staff_delete_list(staffs))


@dp.callback_query(F.data.regexp(r"^delete_staff_\d+$"))
async def admin_delete_staff_confirm_screen(callback: CallbackQuery):
    """Показать подтверждение перед удалением сотрудника"""
    await callback.answer()
    staff_id = int(callback.data.split("_")[2])

    try:
        staffs = await api_request("GET", "/admin/staffs/")
        staff = next((s for s in staffs if s["id"] == staff_id), None)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить сотрудника", _back()))
        return

    if not staff:
        await show(callback.message, failure_screen("Этот сотрудник уже не существует", _back()))
        return

    await show(
        callback.message,
        ui.staff_delete_confirm(staff, back=f"admin_staff_card:{staff_id}"),
    )


@dp.callback_query(F.data.startswith("delete_staff_confirmed_"))
async def admin_delete_staff_confirm(callback: CallbackQuery):
    """Удаление сотрудника после подтверждения"""
    await callback.answer()
    staff_id = int(callback.data.split("_")[3])

    try:
        client_data = await get_client_profile(
            callback.from_user.id,
            callback.from_user.first_name,
            callback.from_user.username,
        )
        business_id = client_data["client"]["business_id"]

        await api_request("DELETE", f"/admin/staff/{staff_id}?business_id={business_id}")
        await show(callback.message, ui.staff_deleted())
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось удалить сотрудника", _back()))


# ========== ПРИВЯЗКА УСЛУГ К СОТРУДНИКАМ ==========

@dp.callback_query(F.data == "admin_assign_services")
async def admin_assign_services_start(callback: CallbackQuery, state: FSMContext):
    """Выбор сотрудника для привязки услуг"""
    await state.clear()
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/")
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить сотрудников", _back()))
        return

    if not staffs:
        await show(callback.message, ui.staff_empty(
            "Привязка услуг", "Сначала добавьте хотя бы одного сотрудника.", add=True,
        ))
        return

    await show(callback.message, ui.assign_staff_list(staffs))


@dp.callback_query(F.data.startswith("assign_staff_"))
async def admin_assign_services_select(callback: CallbackQuery, state: FSMContext):
    """Показ услуг для привязки"""
    await callback.answer()
    staff_id = int(callback.data.split("_")[2])

    try:
        services = await api_request("GET", "/admin/services/")
        assigned_service_ids = await _assigned_service_ids(services, staff_id)
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить услуги", _back()))
        return

    if not services:
        await show(callback.message, ui.service_empty_for_assign())
        return

    # Сохраняем данные в состояние
    await state.update_data(
        staff_id=staff_id,
        selected_services=assigned_service_ids.copy(),
        original_services=assigned_service_ids.copy(),
    )
    await show(callback.message, ui.assign_services(services, assigned_service_ids))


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
        await show(callback.message, api_error_screen(e, "Не получилось загрузить услуги", _back()))
        return

    await show(callback.message, ui.assign_services(services, selected_services))


@dp.callback_query(F.data == "save_staff_services")
async def admin_save_staff_services(callback: CallbackQuery, state: FSMContext):
    """Сохранение привязок услуг к сотруднику"""
    await callback.answer()

    data = await state.get_data()
    staff_id = data.get("staff_id")
    selected_services = data.get("selected_services", [])
    original_services = data.get("original_services", [])

    try:
        client_data = await get_client_profile(
            callback.from_user.id,
            callback.from_user.first_name,
            callback.from_user.username,
        )
        business_id = client_data["client"]["business_id"]

        for service_id in original_services:
            if service_id in selected_services:
                continue
            await api_request(
                "DELETE",
                f"/admin/staff-service/{staff_id}/{service_id}",
            )

        for service_id in selected_services:
            if service_id in original_services:
                continue
            staff_service_data = {
                "staff_id": staff_id,
                "service_id": service_id,
                "business_id": business_id
            }
            await api_request("POST", "/admin/staff-service/", staff_service_data)

        await show(callback.message, ui.assign_saved(len(selected_services)))
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось сохранить привязки", _back()))
    await state.clear()
