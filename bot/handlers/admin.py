# Админ хендлеры - управление записями и админ-панель
#
# Здесь только логика (API, состояния FSM). Вся визуальная часть — в bot.ui.

import asyncio
import hashlib
from datetime import date, datetime, timedelta

from aiogram import F
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardMarkup, Message

from bot.config.config import bot_config
from bot.handlers.admin_widgets import start_admin_day_widget
from bot.init_bot import dp
from bot.states import AdminStates
from bot.states.admin_booking import AdminBookingStates
from bot.ui import admin as ui
from bot.ui.core import (
    Appt,
    Screen,
    api_error_screen,
    failure_screen,
    flow_reply,
    keyboard,
    local_now,
    nav,
    notice,
    parse_appt,
    send,
    show,
)
from bot.utils import api_request, get_client_profile, utc_to_local
from bot.utils.api import APIRequestError, SubscriptionInactiveError, api_download_file
from bot.utils.context import current_api_key, current_owner_tg_id
from bot.utils.logger import logger

# ───────────────────────── Хелперы ────────────────────────

def _today() -> date:
    return local_now().date()


def _back() -> InlineKeyboardMarkup:
    return keyboard(nav(back="admin_back"))


def _to_records() -> InlineKeyboardMarkup:
    return keyboard(nav(back="admin_all_appointments", back_label="‹ К записям"))


def _parse_all(raw: list[dict]) -> list[Appt]:
    return [parse_appt(a, utc_to_local) for a in raw]


def _booking_ctx(data: dict) -> dict:
    """Что уже выбрано при создании записи админом — для карточки-резюме."""
    return {
        "service": data.get("service_name"),
        "price": data.get("service_price"),
        "duration": data.get("duration_minutes"),
        "staff": data.get("staff_name"),
    }


def _booking_slot_ctx(data: dict) -> dict:
    start = utc_to_local(datetime.fromisoformat(data["start_time"]))
    end = utc_to_local(datetime.fromisoformat(data["end_time"]))
    return {
        "day": start.date(),
        "slot": f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')}",
        "today": _today(),
    }


def _counts(appts: list[Appt], unmarked_n: int, today: date) -> dict:
    tomorrow = today + timedelta(days=1)
    week_end = today + timedelta(days=7)
    return {
        "today": sum(1 for a in appts if a.start.date() == today),
        "tomorrow": sum(1 for a in appts if a.start.date() == tomorrow),
        "week": sum(1 for a in appts if today <= a.start.date() <= week_end),
        "all": len(appts),
        "unmarked": unmarked_n,
    }


def _dashboard_stats(all_raw: list[dict], unmarked_raw: list[dict]) -> dict:
    today = _today()
    appts = _parse_all(all_raw)
    counts = _counts(appts, len(unmarked_raw), today)
    now = local_now()
    upcoming = [a for a in appts if a.status == "scheduled" and a.start >= now]
    return {
        "today": counts["today"],
        "tomorrow": counts["tomorrow"],
        "unmarked": counts["unmarked"],
        "next": min(upcoming, key=lambda a: a.start) if upcoming else None,
    }


async def _business_client_telegram_ids() -> list[int]:
    """Fetch only this API key's customer Telegram IDs, using bounded pages."""
    page_size = 500
    offset = 0
    expected_total: int | None = None
    telegram_ids: list[int] = []
    seen: set[int] = set()

    while expected_total is None or offset < expected_total:
        page = await api_request(
            "GET",
            "/admin/business/clients/telegram-ids/",
            params={"limit": page_size, "offset": offset},
        )
        if not isinstance(page, dict):
            raise APIRequestError("API_ERROR", "Client Telegram ID response is invalid")

        page_total = page.get("total")
        page_ids = page.get("telegram_ids")
        if (
            type(page_total) is not int
            or page_total < 0
            or not isinstance(page_ids, list)
            or len(page_ids) > page_size
        ):
            raise APIRequestError("API_ERROR", "Client Telegram ID page is invalid")
        if expected_total is None:
            expected_total = page_total
        elif page_total != expected_total:
            raise APIRequestError("API_ERROR", "Client list changed during pagination")

        if not page_ids:
            if offset < expected_total:
                raise APIRequestError("API_ERROR", "Client Telegram ID pagination ended early")
            break
        if any(type(user_id) is not int or user_id <= 0 for user_id in page_ids):
            raise APIRequestError("API_ERROR", "Client Telegram ID page contains invalid IDs")

        for user_id in page_ids:
            if user_id not in seen:
                telegram_ids.append(user_id)
                seen.add(user_id)
        offset += len(page_ids)
        if offset > expected_total:
            raise APIRequestError("API_ERROR", "Client Telegram ID pagination exceeded total")

    if expected_total is None or len(telegram_ids) != expected_total:
        raise APIRequestError("API_ERROR", "Client Telegram ID count does not match total")
    return telegram_ids


async def _business_client_telegram_total() -> int:
    page = await api_request(
        "GET",
        "/admin/business/clients/telegram-ids/",
        params={"limit": 1, "offset": 0},
    )
    if not isinstance(page, dict):
        raise APIRequestError("API_ERROR", "Client Telegram ID response is invalid")
    total = page.get("total")
    telegram_ids = page.get("telegram_ids")
    if (
        type(total) is not int
        or total < 0
        or not isinstance(telegram_ids, list)
        or len(telegram_ids) != min(1, total)
        or any(type(user_id) is not int or user_id <= 0 for user_id in telegram_ids)
    ):
        raise APIRequestError("API_ERROR", "Client Telegram ID count is invalid")
    return total


def _is_business_owner(user, chat=None) -> bool:
    owner_tg_id = current_owner_tg_id.get()
    return (
        owner_tg_id is not None
        and owner_tg_id == user.id
        and (
            chat is None
            or (chat.type == "private" and chat.id == owner_tg_id)
        )
    )


def _analytics_period_days(data: dict) -> int:
    days = data.get("analytics_period_days", 30)
    return days if type(days) is int and days in (7, 30, 90) else 30


def _analytics_period_params(days: int) -> dict[str, str]:
    end = _today()
    start = end - timedelta(days=days - 1)
    return {"from_date": start.isoformat(), "to_date": end.isoformat()}


async def _analytics_owner_allowed(callback: CallbackQuery) -> bool:
    chat = callback.message.chat if callback.message else None
    if not _is_business_owner(callback.from_user, chat):
        await callback.answer("Раздел доступен только владельцу бизнеса.", show_alert=True)
        return False
    await callback.answer()
    return True


def _validate_analytics_page(data, limit: int, offset: int) -> dict:
    if (
        not isinstance(data, dict)
        or type(data.get("total")) is not int
        or data["total"] < 0
        or data.get("limit") != limit
        or data.get("offset") != offset
        or not isinstance(data.get("items"), list)
        or len(data["items"]) > limit
    ):
        raise APIRequestError("API_ERROR", "Analytics page response is invalid")
    return data


async def _show_analytics_menu(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await show(callback.message, ui.analytics_menu(_analytics_period_days(data)))


async def _send_broadcast(bot, telegram_ids: list[int], text: str) -> tuple[int, int]:
    sent = 0
    failed = 0
    for user_id in telegram_ids:
        try:
            await bot.send_message(chat_id=user_id, text=text, parse_mode=None)
            sent += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                await bot.send_message(chat_id=user_id, text=text, parse_mode=None)
                sent += 1
            except TelegramAPIError:
                failed += 1
        except TelegramAPIError:
            failed += 1
        await asyncio.sleep(0.05)
    return sent, failed


async def send_admin_panel(message: Message, edit: bool = False):
    """Отправить админ-панель (со сводкой дня)"""
    try:
        key = current_api_key.get()
        # Сводка дня и заодно проверка подписки (админские endpoint'ы закрыты при неактивной подписке)
        results = await asyncio.gather(
            api_request("GET", "/admin/appointments/", api_key=key),
            api_request("GET", "/admin/appointments/unmarked/", api_key=key),
            return_exceptions=True,
        )
        for r in results:
            if isinstance(r, SubscriptionInactiveError):
                raise r

        stats = None
        if any(isinstance(r, Exception) for r in results):
            # Сводку получить не удалось — проверяем доступ как раньше и показываем панель без неё
            await api_request("GET", "/admin/services/", api_key=key)
        else:
            stats = _dashboard_stats(results[0], results[1])

        screen = ui.panel(stats, _today())

    except SubscriptionInactiveError as e:
        # Показываем баннер о неактивной подписке
        business_id = getattr(e, "business_id", None) or "N/A"
        screen = ui.subscription_expired(business_id, getattr(bot_config, "admin_username", None))

    if edit:
        await show(message, screen)
    else:
        await send(message, screen)


@dp.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    """Обработчик команды /admin для владельца бизнеса"""
    await state.clear()
    try:
        client_data = await get_client_profile(
            message.from_user.id,
            message.from_user.first_name,
            message.from_user.username,
        )
        if not client_data.get("is_owner"):
            await send(message, Screen(notice("info", "Эта команда доступна только владельцу бизнеса")))
            return

        await send_admin_panel(message)
    except SubscriptionInactiveError:
        # Обработка уже в send_admin_panel
        await send_admin_panel(message)


@dp.callback_query(F.data == "admin_back")
async def admin_back(callback: CallbackQuery, state: FSMContext):
    """Вернуться в админ-панель"""
    await state.clear()
    await callback.answer()
    await send_admin_panel(callback.message, edit=True)


@dp.callback_query(F.data == "admin_broadcast_start")
async def admin_broadcast_start(callback: CallbackQuery, state: FSMContext):
    try:
        if not _is_business_owner(callback.from_user, callback.message.chat):
            await callback.answer("Рассылка доступна только владельцу бизнеса.", show_alert=True)
            return
        await callback.answer()
        recipient_count = await _business_client_telegram_total()
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось загрузить список клиентов", _back()),
        )
        return

    if not recipient_count:
        await show(callback.message, ui.broadcast_no_recipients())
        return

    await state.clear()
    await state.update_data(
        ui_msg_id=callback.message.message_id,
        broadcast_owner_tg_id=callback.from_user.id,
        broadcast_recipient_count=recipient_count,
    )
    await show(callback.message, ui.broadcast_compose(recipient_count))
    await state.set_state(AdminStates.broadcast_message)


@dp.message(AdminStates.broadcast_message)
async def admin_broadcast_message(message: Message, state: FSMContext):
    data = await state.get_data()
    text = (message.text or "").strip()
    if not text:
        await flow_reply(
            message,
            state,
            ui.broadcast_compose(
                data.get("broadcast_recipient_count", 0),
                "Отправьте текстовое сообщение.",
            ),
        )
        return
    if len(text) > 4096:
        await flow_reply(
            message,
            state,
            ui.broadcast_compose(
                data.get("broadcast_recipient_count", 0),
                "Текст не должен превышать 4096 символов.",
            ),
        )
        return

    try:
        recipient_count = await _business_client_telegram_total()
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await flow_reply(
            message,
            state,
            api_error_screen(exc, "Не получилось загрузить список клиентов", _back()),
        )
        await state.clear()
        return
    if not recipient_count:
        await flow_reply(message, state, ui.broadcast_no_recipients())
        await state.clear()
        return

    await state.update_data(
        broadcast_message=text,
        broadcast_recipient_count=recipient_count,
    )
    await flow_reply(message, state, ui.broadcast_confirm(text, recipient_count))
    await state.set_state(AdminStates.broadcast_confirm)


@dp.callback_query(F.data == "broadcast_cancel")
async def admin_broadcast_cancel(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer("Рассылка отменена")
    await show(callback.message, ui.broadcast_cancelled())


@dp.callback_query(F.data == "broadcast_confirm")
async def admin_broadcast_confirm(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.broadcast_confirm.state:
        await callback.answer("Предпросмотр рассылки устарел.", show_alert=True)
        return
    data = await state.get_data()
    if data.get("broadcast_owner_tg_id") != callback.from_user.id:
        await state.clear()
        await callback.answer("Рассылка доступна только её владельцу.", show_alert=True)
        return
    await callback.answer()
    text = data.get("broadcast_message")
    if not isinstance(text, str) or not text or len(text) > 4096:
        await state.clear()
        await show(callback.message, ui.broadcast_cancelled())
        return

    try:
        if not _is_business_owner(callback.from_user, callback.message.chat):
            await state.clear()
            await show(callback.message, ui.broadcast_cancelled())
            return
        telegram_ids = await _business_client_telegram_ids()
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await state.clear()
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось загрузить список клиентов", _back()),
        )
        return

    if not telegram_ids:
        await state.clear()
        await show(callback.message, ui.broadcast_no_recipients())
        return
    if len(telegram_ids) != data.get("broadcast_recipient_count"):
        await state.update_data(broadcast_recipient_count=len(telegram_ids))
        await show(
            callback.message,
            ui.broadcast_confirm(text, len(telegram_ids), recipients_changed=True),
        )
        return

    await state.clear()
    await show(callback.message, ui.broadcast_sending(len(telegram_ids)))
    sent, failed = await _send_broadcast(callback.bot, telegram_ids, text)
    logger.info(
        "business_broadcast_completed",
        bot_id=callback.bot.id,
        recipients=len(telegram_ids),
        sent=sent,
        failed=failed,
    )
    await show(callback.message, ui.broadcast_finished(sent, failed))


@dp.callback_query(F.data == "admin_subscription_info")
async def admin_subscription_info(callback: CallbackQuery):
    """Показать информацию о подписке"""
    await callback.answer()

    try:
        info = await api_request("GET", "/admin/subscription_info/", api_key=current_api_key.get())
        await show(callback.message, ui.subscription_info(
            info.get("subscription_plan"),
            info.get("subscription_expires_at"),
            info.get("subscription_days_left"),
            getattr(bot_config, "admin_username", None),
        ))
    except SubscriptionInactiveError:
        await send_admin_panel(callback.message, edit=True)


# ───────────────────────── Записи ─────────────────────────

@dp.callback_query(F.data == "admin_all_appointments")
async def admin_all_appointments(callback: CallbackQuery):
    """Показать меню фильтров для записей"""
    await callback.answer()

    try:
        # Получаем количество записей по периодам
        all_raw = await api_request("GET", "/admin/appointments/", api_key=current_api_key.get())
        unmarked_raw = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())

        counts = _counts(_parse_all(all_raw), len(unmarked_raw), _today())
        await show(callback.message, ui.appointments_menu(counts))

    except SubscriptionInactiveError:
        await send_admin_panel(callback.message, edit=True)
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить записи", _back()))


@dp.callback_query(F.data == "admin_analytics")
async def admin_analytics(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    await state.update_data(analytics_period_days=_analytics_period_days(await state.get_data()))
    await _show_analytics_menu(callback, state)


@dp.callback_query(F.data.startswith("analytics_period:"))
async def admin_analytics_set_period(callback: CallbackQuery, state: FSMContext):
    if not _is_business_owner(
        callback.from_user,
        callback.message.chat if callback.message else None,
    ):
        await callback.answer("Раздел доступен только владельцу бизнеса.", show_alert=True)
        return
    try:
        days = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Период не распознан.", show_alert=True)
        return
    if days not in (7, 30, 90):
        await callback.answer("Недоступный период.", show_alert=True)
        return

    await callback.answer()
    await state.update_data(analytics_period_days=days)
    await _show_analytics_menu(callback, state)


async def _render_analytics_appointments(
    callback: CallbackQuery,
    state: FSMContext,
    page: int,
) -> None:
    period_days = _analytics_period_days(await state.get_data())
    limit = 10
    offset = page * limit
    try:
        data = await api_request(
            "GET",
            "/admin/analytics/appointments/",
            params={
                **_analytics_period_params(period_days),
                "limit": limit,
                "offset": offset,
            },
        )
        data = _validate_analytics_page(data, limit, offset)
        if (
            not isinstance(data.get("period"), dict)
            or not isinstance(data.get("status_counts"), dict)
            or not isinstance(data.get("popular_times"), list)
        ):
            raise APIRequestError("API_ERROR", "Analytics response is invalid")
        await show(
            callback.message,
            ui.analytics_appointments(
                data,
                _parse_all(data["items"]),
                period_days=period_days,
                page=page,
            ),
        )
    except Exception as exc:
        await show(
            callback.message,
            api_error_screen(
                exc,
                "Не получилось загрузить аналитику записей",
                ui.analytics_menu(period_days).markup,
            ),
        )


@dp.callback_query(F.data == "analytics_appointments")
async def admin_analytics_appointments(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    await _render_analytics_appointments(callback, state, page=0)


@dp.callback_query(F.data.regexp(r"^analytics_appointments_page:\d+$"))
async def admin_analytics_appointments_page(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    page = int(callback.data.rsplit(":", 1)[1])
    await _render_analytics_appointments(callback, state, page)


async def _render_analytics_overview(
    callback: CallbackQuery,
    state: FSMContext,
    endpoint: str,
    heading: str,
    renderer,
) -> None:
    period_days = _analytics_period_days(await state.get_data())
    try:
        data = await api_request(
            "GET",
            endpoint,
            params=_analytics_period_params(period_days),
        )
        if not isinstance(data, dict) or not isinstance(data.get("period"), dict):
            raise APIRequestError("API_ERROR", "Analytics response is invalid")
        await show(callback.message, renderer(data, period_days=period_days))
    except Exception as exc:
        await show(
            callback.message,
            api_error_screen(
                exc,
                f"Не получилось загрузить раздел «{heading}»",
                ui.analytics_menu(period_days).markup,
            ),
        )


@dp.callback_query(F.data == "analytics_staff_load")
async def admin_analytics_staff_load(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    await _render_analytics_overview(
        callback,
        state,
        "/admin/analytics/staff-load/",
        "Загрузка мастеров",
        ui.analytics_staff_load,
    )


@dp.callback_query(F.data == "analytics_revenue")
async def admin_analytics_revenue(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    await _render_analytics_overview(
        callback,
        state,
        "/admin/analytics/revenue/",
        "Выручка",
        ui.analytics_revenue,
    )


@dp.callback_query(F.data == "analytics_services")
async def admin_analytics_services(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    await _render_analytics_overview(
        callback,
        state,
        "/admin/analytics/services/",
        "Популярность услуг",
        ui.analytics_services,
    )


async def _render_analytics_clients(
    callback: CallbackQuery,
    state: FSMContext,
    page: int,
) -> None:
    period_days = _analytics_period_days(await state.get_data())
    limit = 10
    offset = page * limit
    try:
        data = await api_request(
            "GET",
            "/admin/analytics/clients/",
            params={
                **_analytics_period_params(period_days),
                "limit": limit,
                "offset": offset,
            },
        )
        data = _validate_analytics_page(data, limit, offset)
        if (
            not isinstance(data.get("period"), dict)
            or type(data.get("total_clients")) is not int
            or type(data.get("new_clients")) is not int
            or type(data.get("active_clients")) is not int
            or type(data.get("returning_clients")) is not int
            or not isinstance(data.get("repeat_rate_percent"), (int, float))
        ):
            raise APIRequestError("API_ERROR", "Analytics response is invalid")
        for item in data["items"]:
            for field in ("created_at", "last_visit"):
                value = item.get(field)
                if value:
                    item[field] = utc_to_local(datetime.fromisoformat(value)).isoformat()
        await show(
            callback.message,
            ui.analytics_clients(data, period_days=period_days, page=page),
        )
    except Exception as exc:
        await show(
            callback.message,
            api_error_screen(
                exc,
                "Не получилось загрузить аналитику клиентов",
                ui.analytics_menu(period_days).markup,
            ),
        )


@dp.callback_query(F.data == "analytics_clients")
async def admin_analytics_clients(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    await _render_analytics_clients(callback, state, page=0)


@dp.callback_query(F.data.regexp(r"^analytics_clients_page:\d+$"))
async def admin_analytics_clients_page(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    page = int(callback.data.rsplit(":", 1)[1])
    await _render_analytics_clients(callback, state, page)


@dp.callback_query(F.data == "analytics_export")
async def admin_analytics_export(callback: CallbackQuery, state: FSMContext):
    if not await _analytics_owner_allowed(callback):
        return
    period_days = _analytics_period_days(await state.get_data())
    dates = _analytics_period_params(period_days)
    try:
        content = await api_download_file(
            "/admin/analytics/export/",
            params=dates,
        )
        filename = f"appointments_{dates['from_date']}_{dates['to_date']}.csv"
        await callback.message.answer_document(
            BufferedInputFile(content, filename=filename),
            caption="Экспорт записей готов.",
        )
        await show(callback.message, ui.analytics_menu(period_days))
    except APIRequestError as exc:
        if exc.code == "EXPORT_TOO_LARGE":
            screen = failure_screen(
                "Файл слишком большой для отправки в Telegram. Выберите более короткий период.",
                ui.analytics_menu(period_days).markup,
            )
        else:
            screen = api_error_screen(
                exc,
                "Не получилось экспортировать записи",
                ui.analytics_menu(period_days).markup,
            )
        await show(callback.message, screen)
    except Exception as exc:
        await show(
            callback.message,
            api_error_screen(
                exc,
                "Не получилось экспортировать записи",
                ui.analytics_menu(period_days).markup,
            ),
        )


@dp.callback_query(F.data == "admin_day_grid")
async def admin_day_grid(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        await start_admin_day_widget(callback.message, state, _today())
    except (APIRequestError, SubscriptionInactiveError, OSError, ValueError) as exc:
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось загрузить обзор дня", _to_records()),
        )
    except TelegramAPIError as exc:
        logger.error(
            "admin_day_widget_send_failed: %s",
            exc,
            user_id=callback.from_user.id,
            error=str(exc),
        )
        await show(
            callback.message,
            failure_screen(
                "Telegram не смог открыть виджет обзора дня.",
                _to_records(),
            ),
        )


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
            await show(callback.message, ui.empty_list("История записей"))
            return

        await render_appointment_list(
            callback,
            appointments=history,
            title="История записей",
            list_source="history",
            page=page,
        )

    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить историю", _to_records()))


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
    hint = "Отметьте, как прошёл визит." if list_source == "filter_unmarked" else None
    await show(callback.message, ui.appointment_list(
        _parse_all(appointments),
        list_title=title,
        list_source=list_source,
        page=page,
        with_date=list_source != "filter_today",
        hint=hint,
    ))


@dp.callback_query(F.data.startswith("apt_filter:"))
async def show_filtered_appointments(callback: CallbackQuery, page: int = 0, filter_type: str = None):
    """Показать компактный список записей по выбранному фильтру"""
    try:
        await callback.answer()
    except Exception:
        # callback уже мог быть отвечен раньше — это не ошибка.
        pass

    # filter_type передаётся явным параметром при вызове из других хендлеров
    # (например, после смены статуса записи). Если не передан — берём из callback_data,
    # как при обычном нажатии на кнопку фильтра.
    if filter_type is None:
        filter_type = callback.data.split(":")[1]

    try:
        # Для неотмеченных используем отдельный endpoint
        if filter_type == "unmarked":
            all_raw = await api_request("GET", "/admin/appointments/unmarked/", api_key=current_api_key.get())
        else:
            all_raw = await api_request("GET", "/admin/appointments/", api_key=current_api_key.get())
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить записи", _to_records()))
        return

    # Фильтруем записи (по локальной дате бизнеса)
    today = _today()
    tomorrow = today + timedelta(days=1)
    week_end = today + timedelta(days=7)

    if filter_type in ("unmarked", "all"):
        filtered = list(all_raw)
    else:
        filtered = []
        for raw in all_raw:
            apt_date = utc_to_local(datetime.fromisoformat(raw["start_time"])).date()
            if filter_type == "today" and apt_date == today or filter_type == "tomorrow" and apt_date == tomorrow or filter_type == "week" and today <= apt_date <= week_end:
                filtered.append(raw)
        # Повестка дня — по порядку времени
        filtered.sort(key=lambda r: r["start_time"])

    list_title = ui.FILTER_TITLES[filter_type]

    if not filtered:
        await show(callback.message, ui.empty_list(list_title))
        return

    await render_appointment_list(
        callback,
        appointments=filtered,
        title=list_title,
        list_source=f"filter_{filter_type}",
        page=page,
    )


@dp.callback_query(F.data.regexp(r"^filter_\w+_page:\d+$"))
async def filter_page_handler(callback: CallbackQuery):
    """Пагинация для отфильтрованных списков"""
    source, page_str = callback.data.rsplit(":", 1)
    filter_type = source.replace("filter_", "").rsplit("_page", 1)[0] if source.endswith("_page") else source.replace("filter_", "")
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
            await show(callback.message, failure_screen(
                "Эта запись больше недоступна",
                keyboard(nav(back=f"apt_list_back:{list_source}:{page_str}", back_label="‹ К списку")),
            ))
            return

        await show(callback.message, ui.appointment_card(
            parse_appt(apt, utc_to_local), list_source=list_source, page=page_str, today=_today(),
        ))

    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить запись", _back()))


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
            await show(callback.message, failure_screen(
                "Запись не найдена",
                keyboard(nav(back=f"apt_list_back:{list_source}:{page}", back_label="‹ К списку")),
            ))
            return

        await show(callback.message, ui.confirm_cancel_apt(
            parse_appt(apt, utc_to_local), list_source=list_source, page=page, today=_today(),
        ))

    except Exception:
        await show(callback.message, failure_screen("Не получилось загрузить запись", _back()))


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
        await show(callback.message, ui.apt_cancelled())

    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось отменить запись", _back()))


async def _mark_appointment(callback: CallbackQuery, new_status: str, ok_text: str):
    """Отметить запись как выполненную / «не пришёл» и обновить список «без отметки»."""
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
            params={"client_id": apt["client_id"], "new_status": new_status},
            api_key=current_api_key.get()
        )

        await callback.answer(ok_text)
        await show_filtered_appointments(callback, page=0, filter_type="unmarked")

    except Exception as e:
        error_msg = "Слишком много запросов" if "RATE_LIMIT" in str(e) else "Не получилось обновить статус"
        await callback.answer(error_msg, show_alert=True)


@dp.callback_query(F.data.startswith("admin_status_completed:"))
async def mark_appointment_completed(callback: CallbackQuery):
    """Отметить запись как выполненную"""
    await _mark_appointment(callback, "completed", "Отмечено: выполнено")


@dp.callback_query(F.data.startswith("admin_status_no_show:"))
async def mark_appointment_no_show(callback: CallbackQuery):
    """Отметить запись как 'не пришел'"""
    await _mark_appointment(callback, "no_show", "Отмечено: клиент не пришёл")


# ───────────────────────── Сотрудники и услуги (меню) ─────

@dp.callback_query(F.data == "admin_manage_staffs")
async def admin_manage_staffs(callback: CallbackQuery, state: FSMContext):
    """Меню управления сотрудниками"""
    await state.clear()
    await callback.answer()
    try:
        staffs = await api_request("GET", "/admin/staffs/", api_key=current_api_key.get())
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить сотрудников", _back()))
        return

    await show(callback.message, ui.staffs_menu(staffs))


@dp.callback_query(F.data == "admin_manage_services")
async def admin_manage_services(callback: CallbackQuery, state: FSMContext):
    """Меню управления услугами"""
    await state.clear()
    await callback.answer()
    try:
        services = await api_request("GET", "/admin/services/", api_key=current_api_key.get())
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить услуги", _back()))
        return

    await show(callback.message, ui.services_menu(services))


# ───────────────────────── Создание записи админом ────────

@dp.callback_query(F.data == "admin_create_appointment")
async def admin_create_appointment_start(callback: CallbackQuery, state: FSMContext):
    """Начало создания записи администратором"""
    await callback.answer()
    await state.clear()

    try:
        services = await api_request("GET", "/api/v1/services/", api_key=current_api_key.get())

        if not services:
            await show(callback.message, ui.book_no_services())
            return

        await show(callback.message, ui.book_services(services))
        await state.set_state(AdminBookingStates.choosing_service)
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить услуги", _back()))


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
            await show(callback.message, failure_screen("Эта услуга больше недоступна", _back()))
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
            await show(callback.message, ui.book_no_staff())
            await state.clear()
            return

        await state.update_data(staff_names={str(s["id"]): s["name"] for s in staffs})
        await show(callback.message, ui.book_staffs(
            staffs, service=service["name"], price=service["price"], duration=service["duration_minutes"],
        ))
        await state.set_state(AdminBookingStates.choosing_staff)
    except Exception as e:
        await show(callback.message, api_error_screen(e, "Не получилось загрузить мастеров", _back()))
        await state.clear()


@dp.callback_query(F.data.startswith("admin_book_staff:"))
async def admin_book_select_staff(callback: CallbackQuery, state: FSMContext):
    """Выбор мастера — показываем дни со свободными слотами"""
    await callback.answer()
    staff_id = int(callback.data.split(":")[1])

    data = await state.get_data()
    service_id = data.get("service_id")
    if not service_id:
        await show(callback.message, failure_screen("Данные потерялись, начните заново", _back()))
        await state.clear()
        return

    staff_name = (data.get("staff_names") or {}).get(str(staff_id), "")
    await state.update_data(staff_id=staff_id, staff_name=staff_name)

    try:
        free_days = await api_request(
            "GET",
            f"/api/v1/staffs/{staff_id}/free-days/",
            params={"service_id": service_id},
            api_key=current_api_key.get()
        )
    except Exception:
        await show(callback.message, failure_screen("Не получилось загрузить свободные дни", _back()))
        await state.clear()
        return

    if isinstance(free_days, dict):
        free_days = free_days.get("days", []) or list(free_days.values())

    days: list[tuple[date, object]] = []
    if isinstance(free_days, list):
        for day in free_days:
            date_value = day.get("date") if isinstance(day, dict) else str(day)
            count = day.get("slots_count") if isinstance(day, dict) else None
            if not date_value:
                continue
            try:
                days.append((datetime.strptime(date_value, "%Y-%m-%d").date(), count))
            except ValueError:
                continue

    if not days:
        await show(callback.message, ui.book_no_days())
        await state.clear()
        return

    data = await state.get_data()
    await show(callback.message, ui.book_dates(
        days, service_id=service_id, **_booking_ctx(data),
    ))
    await state.set_state(AdminBookingStates.choosing_date)


@dp.callback_query(F.data.startswith("admin_book_date:"))
async def admin_book_select_date(callback: CallbackQuery, state: FSMContext):
    """Выбор даты — показываем свободное время"""
    await callback.answer()
    date_str = callback.data.split(":")[1]

    data = await state.get_data()
    staff_id = data.get("staff_id")
    service_id = data.get("service_id")

    if not staff_id or not service_id:
        await show(callback.message, failure_screen("Данные потерялись, начните заново", _back()))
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
        await show(callback.message, failure_screen("Не получилось загрузить свободное время", _back()))
        await state.clear()
        return

    if not free_slots or (isinstance(free_slots, dict) and "detail" in free_slots):
        await show(callback.message, ui.book_no_slots())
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
        times.append(utc_to_local(dt).strftime("%H:%M"))
        time_values.append(str(slot_value))

    if not times:
        await show(callback.message, ui.book_no_slots())
        await state.clear()
        return

    await state.update_data(available_slots=time_values)

    await show(callback.message, ui.book_slots(
        times,
        staff_id=staff_id,
        **_booking_ctx(data),
        day=datetime.strptime(date_str, "%Y-%m-%d").date(),
        today=_today(),
    ))
    await state.set_state(AdminBookingStates.choosing_time)


@dp.callback_query(F.data.startswith("admin_book_time:"))
async def admin_book_select_time(callback: CallbackQuery, state: FSMContext):
    """Выбор времени — запрашиваем имя клиента"""
    await callback.answer()

    try:
        slot_idx = int(callback.data.split(":")[1])
    except (ValueError, IndexError):
        await show(callback.message, failure_screen("Не получилось определить время", _back()))
        await state.clear()
        return

    data = await state.get_data()
    available_slots = data.get("available_slots", [])

    if slot_idx >= len(available_slots):
        await show(callback.message, failure_screen("Это время больше недоступно", _back()))
        await state.clear()
        return

    start_time_str = available_slots[slot_idx]
    duration_minutes = data.get("duration_minutes", 60)

    try:
        start_time = datetime.fromisoformat(start_time_str)
    except Exception:
        await show(callback.message, failure_screen("Не получилось обработать время", _back()))
        await state.clear()
        return

    end_time = start_time + timedelta(minutes=duration_minutes)

    await state.update_data(
        start_time=start_time.isoformat(),
        end_time=end_time.isoformat(),
        ui_msg_id=callback.message.message_id,
    )

    data = await state.get_data()
    await show(callback.message, ui.book_ask_name(**_booking_ctx(data), **_booking_slot_ctx(data)))
    await state.set_state(AdminBookingStates.entering_name)


@dp.message(AdminBookingStates.entering_name)
async def admin_book_enter_name(message: Message, state: FSMContext):
    """Получение имени клиента"""
    client_name = (message.text or "").strip()
    data = await state.get_data()
    if not client_name:
        await flow_reply(message, state, ui.book_ask_name(
            **_booking_ctx(data), **_booking_slot_ctx(data), error="Имя не может быть пустым",
        ))
        return

    await state.update_data(client_name=client_name)
    await flow_reply(message, state, ui.book_ask_phone(
        name=client_name, **_booking_ctx(data), **_booking_slot_ctx(data),
    ))
    await state.set_state(AdminBookingStates.entering_phone)


@dp.message(AdminBookingStates.entering_phone)
async def admin_book_enter_phone(message: Message, state: FSMContext):
    """Получение телефона и создание записи администратором"""
    phone = (message.text or "").strip()
    data = await state.get_data()

    if not phone or len(phone) < 10:
        await flow_reply(message, state, ui.book_ask_phone(
            name=data.get("client_name") or "", **_booking_ctx(data), **_booking_slot_ctx(data),
            error="Похоже, номер указан неверно. Попробуйте ещё раз",
        ))
        return

    client_name = data.get("client_name")
    start_time = data.get("start_time")
    end_time = data.get("end_time")
    service_id = data.get("service_id")
    staff_id = data.get("staff_id")

    async def finish(screen: Screen):
        await flow_reply(message, state, screen)
        await state.clear()

    if not all([client_name, start_time, end_time, service_id, staff_id]):
        await finish(failure_screen("Данные потерялись, начните заново", _back()))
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
        await finish(api_error_screen(e, "Не получилось сохранить данные клиента", _back()))
        return

    client_id = None
    if isinstance(client_response, dict):
        client_obj = client_response.get("client")
        if isinstance(client_obj, dict):
            client_id = client_obj.get("id")

    if not client_id:
        await finish(failure_screen("Не получилось определить клиента", _back()))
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
        if "APPOINTMENT_LIMIT_REACHED" in str(e):
            await finish(ui.book_limit())
        else:
            await finish(api_error_screen(e, "Не получилось создать запись", _back()))
        return

    await finish(ui.book_done(
        service=result["service"]["name"],
        staff=result["staff"]["name"],
        client=client_name,
        start=utc_to_local(datetime.fromisoformat(start_time)),
        end=utc_to_local(datetime.fromisoformat(end_time)),
        today=_today(),
    ))


# ───────────────────────── График работы ──────────────────

def _schedule_back() -> InlineKeyboardMarkup:
    return keyboard(nav(back="admin_manage_schedule"))


def _settings_back() -> InlineKeyboardMarkup:
    return keyboard(nav(back="admin_settings"))


async def _business_profile(user) -> dict:
    profile = await get_client_profile(user.id, user.first_name or "", user.username)
    return profile if isinstance(profile, dict) else {}


async def _show_schedule(message, user) -> None:
    profile = await _business_profile(user)
    await show(
        message,
        ui.schedule_menu(
            profile.get("business_settings"),
            profile.get("business_name"),
        ),
    )


async def _show_business_profile(message, user) -> None:
    profile = await _business_profile(user)
    await show(
        message,
        ui.business_profile_screen(
            profile.get("business_name"),
            profile.get("business_bio"),
        ),
    )


async def _start_business_profile_edit(
    callback: CallbackQuery,
    state: FSMContext,
    field: str,
) -> None:
    await callback.answer()
    try:
        profile = await _business_profile(callback.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить данные бизнеса", _settings_back()))
        return

    bio = profile.get("business_bio")
    if isinstance(bio, str):
        bio = {"description": bio}
    current = bio.get(field) if isinstance(bio, dict) else None
    await state.update_data(
        ui_msg_id=callback.message.message_id,
        business_bio_field=field,
        business_bio_current=current,
    )
    await show(callback.message, ui.ask_business_profile_field(field, current))
    await state.set_state(AdminStates.update_business_bio)


async def _patch_business(message, user, updates: dict, error_text: str) -> bool:
    try:
        await api_request("PATCH", "/admin/business/", updates)
        await _show_schedule(message, user)
        return True
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(message, api_error_screen(exc, error_text, _schedule_back()))
        return False


@dp.callback_query(F.data == "admin_settings")
async def admin_settings(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    await show(callback.message, ui.settings_menu())


@dp.callback_query(F.data == "admin_manage_schedule")
async def admin_manage_schedule(callback: CallbackQuery, state: FSMContext):
    """Меню управления графиком работы"""
    await state.clear()
    await callback.answer()
    try:
        await _show_schedule(callback.message, callback.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить настройки бизнеса", _schedule_back()))


@dp.callback_query(F.data == "admin_business_profile")
async def admin_business_profile(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    try:
        await _show_business_profile(callback.message, callback.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить данные бизнеса", _settings_back()))


@dp.callback_query(F.data == "admin_edit_business_name")
async def admin_edit_business_name(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        profile = await _business_profile(callback.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить данные бизнеса", _settings_back()))
        return
    await state.update_data(ui_msg_id=callback.message.message_id)
    await show(callback.message, ui.ask_business_name(profile.get("business_name")))
    await state.set_state(AdminStates.update_business_name)


@dp.message(AdminStates.update_business_name)
async def process_business_name(message: Message, state: FSMContext):
    name = (message.text or "").strip()
    if not 2 <= len(name) <= 50:
        await flow_reply(
            message, state,
            ui.ask_business_name(None, "Введите название длиной от 2 до 50 символов."),
        )
        return
    try:
        await api_request("PATCH", "/admin/business/", {"name": name})
        await state.clear()
        await _show_business_profile(message, message.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await flow_reply(message, state, api_error_screen(exc, "Не получилось обновить название", _settings_back()))
        return


@dp.callback_query(F.data == "admin_edit_business_bio")
async def admin_edit_business_bio(callback: CallbackQuery, state: FSMContext):
    await _start_business_profile_edit(callback, state, "description")


@dp.callback_query(F.data == "admin_edit_business_address")
async def admin_edit_business_address(callback: CallbackQuery, state: FSMContext):
    await _start_business_profile_edit(callback, state, "address")


@dp.callback_query(F.data == "admin_edit_business_contacts")
async def admin_edit_business_contacts(callback: CallbackQuery, state: FSMContext):
    await _start_business_profile_edit(callback, state, "contacts")


@dp.message(AdminStates.update_business_bio)
async def process_business_bio(message: Message, state: FSMContext):
    state_data = await state.get_data()
    field = state_data.get("business_bio_field", "description")
    current = state_data.get("business_bio_current")
    bio_value = message.text
    if bio_value is None:
        await flow_reply(
            message,
            state,
            ui.ask_business_profile_field(field, current, "Отправьте значение текстом."),
        )
        return
    bio_value = bio_value.strip()
    if not bio_value:
        await flow_reply(
            message,
            state,
            ui.ask_business_profile_field(field, current, "Значение не должно быть пустым. Для очистки отправьте дефис (-)."),
        )
        return
    if bio_value != "-" and len(bio_value) > {
        "description": 2000,
        "address": 500,
        "contacts": 1000,
    }.get(field, 2000):
        await flow_reply(
            message,
            state,
            ui.ask_business_profile_field(field, current, "Слишком длинное значение. Попробуйте сократить текст."),
        )
        return
    try:
        await api_request(
            "PATCH",
            "/admin/business/",
            {"bio": {field: None if bio_value == "-" else bio_value}},
        )
        await state.clear()
        await _show_business_profile(message, message.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await flow_reply(
            message,
            state,
            api_error_screen(exc, "Не получилось обновить данные бизнеса", _settings_back()),
        )


@dp.callback_query(F.data == "admin_clear_business_bio")
async def admin_clear_business_bio(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    try:
        await api_request("PATCH", "/admin/business/", {"bio": {"description": None}})
        await _show_business_profile(callback.message, callback.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось очистить описание бизнеса", _settings_back()))


@dp.callback_query(F.data == "admin_edit_working_hours")
async def admin_edit_working_hours(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        profile = await _business_profile(callback.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить настройки графика", _schedule_back()))
        return
    await state.update_data(ui_msg_id=callback.message.message_id)
    await show(callback.message, ui.ask_working_hours(profile.get("business_settings")))
    await state.set_state(AdminStates.update_business_hours)


@dp.message(AdminStates.update_business_hours)
async def process_business_hours(message: Message, state: FSMContext):
    parts = (message.text or "").split()
    try:
        if len(parts) != 2:
            raise ValueError
        start, end = (datetime.strptime(part, "%H:%M").strftime("%H:%M") for part in parts)
        if end <= start:
            raise ValueError
    except ValueError:
        await flow_reply(
            message, state,
            ui.ask_working_hours(error="Введите два времени в формате ЧЧ:ММ; конец должен быть позже начала."),
        )
        return
    try:
        await api_request("PATCH", "/admin/business/", {
            "working_hours_start": start,
            "working_hours_end": end,
        })
        await state.clear()
        await _show_schedule(message, message.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await flow_reply(message, state, api_error_screen(exc, "Не получилось обновить рабочее время", _schedule_back()))


@dp.callback_query(F.data == "admin_edit_break")
async def admin_edit_business_break(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        profile = await _business_profile(callback.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить настройки графика", _schedule_back()))
        return
    await state.update_data(ui_msg_id=callback.message.message_id)
    await show(callback.message, ui.ask_business_break(profile.get("business_settings")))
    await state.set_state(AdminStates.update_business_break)


@dp.message(AdminStates.update_business_break)
async def process_business_break(message: Message, state: FSMContext):
    parts = (message.text or "").split()
    try:
        if len(parts) != 2:
            raise ValueError
        start, end = (datetime.strptime(part, "%H:%M").strftime("%H:%M") for part in parts)
        if end <= start:
            raise ValueError
    except ValueError:
        await flow_reply(
            message, state,
            ui.ask_business_break(error="Введите два времени в формате ЧЧ:ММ; конец должен быть позже начала."),
        )
        return
    try:
        await api_request("PATCH", "/admin/business/", {"break_start": start, "break_end": end})
        await state.clear()
        await _show_schedule(message, message.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await flow_reply(message, state, api_error_screen(exc, "Не получилось обновить перерыв", _schedule_back()))


@dp.callback_query(F.data == "admin_clear_business_break")
async def admin_clear_business_break(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    await _patch_business(
        callback.message,
        callback.from_user,
        {"break_start": None, "break_end": None},
        "Не получилось убрать перерыв",
    )


@dp.callback_query(F.data == "admin_edit_weekend_days")
async def admin_edit_weekend_days(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        profile = await _business_profile(callback.from_user)
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(callback.message, api_error_screen(exc, "Не получилось загрузить настройки графика", _schedule_back()))
        return
    settings = profile.get("business_settings") or {}
    selected = settings.get("weekend_days") or []
    await state.update_data(
        ui_msg_id=callback.message.message_id,
        selected_weekend_days=selected.copy(),
    )
    await show(callback.message, ui.weekend_days_screen(selected))
    await state.set_state(AdminStates.update_business_weekends)


@dp.callback_query(F.data.regexp(r"^business_weekend_toggle_[0-6]$"))
async def admin_toggle_weekend_day(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.update_business_weekends.state:
        await callback.answer("Этот экран уже не активен")
        return
    await callback.answer()
    data = await state.get_data()
    selected = set(data.get("selected_weekend_days", []))
    day = int(callback.data.rsplit("_", 1)[1])
    if day in selected:
        selected.remove(day)
    else:
        selected.add(day)
    selected_days = sorted(selected)
    await state.update_data(selected_weekend_days=selected_days)
    await show(callback.message, ui.weekend_days_screen(selected_days))


@dp.callback_query(F.data == "admin_save_weekend_days")
async def admin_save_weekend_days(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.update_business_weekends.state:
        await callback.answer("Этот экран уже не активен")
        return
    await callback.answer()
    data = await state.get_data()
    selected = data.get("selected_weekend_days", [])
    if await _patch_business(
        callback.message,
        callback.from_user,
        {"weekend_days": selected},
        "Не получилось сохранить выходные",
    ):
        await state.clear()


@dp.callback_query(F.data == "admin_edit_reminders")
async def admin_edit_reminders(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        business = await api_request("GET", "/admin/business/")
        if not isinstance(business, dict):
            raise APIRequestError("API_ERROR", "Business response is invalid")
        selected = business.get("reminder_intervals_minutes")
        if (
            not isinstance(selected, list)
            or any(type(value) is not int or value <= 0 for value in selected)
        ):
            raise APIRequestError("API_ERROR", "Business response has invalid reminder intervals")
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось загрузить настройки бизнеса", _settings_back()),
        )
        return
    await state.clear()
    await state.update_data(
        ui_msg_id=callback.message.message_id,
        selected_reminder_intervals=selected,
    )
    await show(callback.message, ui.reminder_intervals_screen(selected))
    await state.set_state(AdminStates.update_business_reminders)


@dp.callback_query(F.data.regexp(r"^reminder_toggle:\d+$"))
async def admin_toggle_reminder_interval(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.update_business_reminders.state:
        await callback.answer("Этот экран уже не активен")
        return
    minutes = int(callback.data.split(":")[1])
    allowed = {value for value, _ in ui.REMINDER_PRESETS}
    if minutes not in allowed:
        await callback.answer("Неизвестный интервал")
        return
    await callback.answer()
    data = await state.get_data()
    selected = set(data.get("selected_reminder_intervals", []))
    if minutes in selected:
        selected.remove(minutes)
    else:
        selected.add(minutes)
    selected_values = sorted(selected, reverse=True)
    await state.update_data(selected_reminder_intervals=selected_values)
    await show(callback.message, ui.reminder_intervals_screen(selected_values))


@dp.callback_query(F.data == "reminder_clear")
async def admin_clear_reminder_intervals(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.update_business_reminders.state:
        await callback.answer("Этот экран уже не активен")
        return
    await callback.answer()
    await state.update_data(selected_reminder_intervals=[])
    await show(callback.message, ui.reminder_intervals_screen([]))


@dp.callback_query(F.data == "reminder_save")
async def admin_save_reminder_intervals(callback: CallbackQuery, state: FSMContext):
    if await state.get_state() != AdminStates.update_business_reminders.state:
        await callback.answer("Этот экран уже не активен")
        return
    await callback.answer()
    selected = sorted(set((await state.get_data()).get("selected_reminder_intervals", [])), reverse=True)
    try:
        result = await api_request(
            "PATCH",
            "/admin/business/",
            {"reminder_intervals_minutes": selected},
        )
        saved = result.get("reminder_intervals_minutes") if isinstance(result, dict) else None
        if not isinstance(saved, list):
            raise APIRequestError("API_ERROR", "Updated business response is missing reminder intervals")
        await state.clear()
        await show(callback.message, ui.reminders_saved(saved))
    except (APIRequestError, SubscriptionInactiveError) as exc:
        await show(
            callback.message,
            api_error_screen(exc, "Не получилось сохранить интервалы напоминаний", _settings_back()),
        )


@dp.callback_query(F.data == "admin_add_exception")
async def admin_add_exception_start(callback: CallbackQuery, state: FSMContext):
    """Начало добавления исключения"""
    await callback.answer()
    await state.clear()
    await state.update_data(ui_msg_id=callback.message.message_id)
    await show(callback.message, ui.ask_exception_date(_today()))
    await state.set_state(AdminStates.waiting_exception_date)


async def _exception_type_screen(state: FSMContext, date_str: str) -> Screen:
    await state.update_data(exception_date=date_str)
    await state.set_state(None)  # дальше выбор кнопкой; состояние вернём при вводе времени
    return ui.choose_exception_type(datetime.strptime(date_str, "%Y-%m-%d").date(), _today())


@dp.message(AdminStates.waiting_exception_date)
async def process_exception_date(message: Message, state: FSMContext):
    """Обработка ввода даты для исключения"""
    try:
        date_obj = datetime.strptime((message.text or "").strip(), "%d.%m.%Y")
    except ValueError:
        await flow_reply(message, state, ui.ask_exception_date(
            _today(), error="Не получилось распознать дату. Используйте формат ДД.ММ.ГГГГ",
        ))
        return

    await flow_reply(message, state, await _exception_type_screen(state, date_obj.strftime("%Y-%m-%d")))


@dp.callback_query(F.data.startswith("exc_date:"))
async def exception_quick_date(callback: CallbackQuery, state: FSMContext):
    """Быстрый выбор даты исключения кнопкой (сегодня / завтра / послезавтра)"""
    await callback.answer()
    date_str = callback.data.split(":", 1)[1]
    try:
        datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        await show(callback.message, failure_screen("Не получилось распознать дату", _schedule_back()))
        await state.clear()
        return

    await state.update_data(ui_msg_id=callback.message.message_id)
    await show(callback.message, await _exception_type_screen(state, date_str))


@dp.callback_query(F.data == "exception_type_nonworking")
async def exception_type_nonworking(callback: CallbackQuery, state: FSMContext):
    """Создание выходного дня"""
    await callback.answer()

    data = await state.get_data()
    date_str = data.get("exception_date")

    if not date_str:
        await show(callback.message, failure_screen("Дата потерялась, начните заново", _schedule_back()))
        await state.clear()
        return

    try:
        await api_request(
            "POST",
            f"/admin/schedule-exception/?date={date_str}&is_working=false",
            api_key=current_api_key.get()
        )
        day = datetime.strptime(date_str, "%Y-%m-%d").date()
        await show(callback.message, ui.exception_off_saved(day, _today()))
        await state.clear()

    except Exception:
        await show(callback.message, failure_screen("Не получилось сохранить исключение", _schedule_back()))
        await state.clear()


@dp.callback_query(F.data == "exception_type_custom")
async def exception_type_custom(callback: CallbackQuery, state: FSMContext):
    """Запрос времени начала для особого графика"""
    await callback.answer()

    data = await state.get_data()
    date_str = data.get("exception_date")
    if not date_str:
        await show(callback.message, failure_screen("Дата потерялась, начните заново", _schedule_back()))
        await state.clear()
        return

    await state.update_data(ui_msg_id=callback.message.message_id)
    await show(callback.message, ui.ask_custom_start(datetime.strptime(date_str, "%Y-%m-%d").date()))
    await state.set_state(AdminStates.waiting_custom_start)


def _exception_day(data: dict) -> date | None:
    raw = data.get("exception_date")
    return datetime.strptime(raw, "%Y-%m-%d").date() if raw else None


@dp.message(AdminStates.waiting_custom_start)
async def process_custom_start_time(message: Message, state: FSMContext):
    """Обработка времени начала"""
    data = await state.get_data()
    try:
        start = datetime.strptime((message.text or "").strip(), "%H:%M").strftime("%H:%M")
    except ValueError:
        await flow_reply(message, state, ui.ask_custom_start(
            _exception_day(data), error="Не получилось распознать время. Используйте формат ЧЧ:ММ",
        ))
        return

    await state.update_data(custom_start=start)
    await flow_reply(message, state, ui.ask_custom_end(start, _exception_day(data)))
    await state.set_state(AdminStates.waiting_custom_end)


@dp.message(AdminStates.waiting_custom_end)
async def process_custom_end_time(message: Message, state: FSMContext):
    """Обработка времени окончания и создание исключения"""
    data = await state.get_data()
    date_str = data.get("exception_date")
    custom_start = data.get("custom_start")

    try:
        custom_end = datetime.strptime((message.text or "").strip(), "%H:%M").strftime("%H:%M")
    except ValueError:
        await flow_reply(message, state, ui.ask_custom_end(
            custom_start or "", _exception_day(data),
            error="Не получилось распознать время. Используйте формат ЧЧ:ММ",
        ))
        return

    if not date_str or not custom_start:
        await flow_reply(message, state, failure_screen("Данные потерялись, начните заново", _schedule_back()))
        await state.clear()
        return

    try:
        await api_request(
            "POST",
            f"/admin/schedule-exception/?date={date_str}&is_working=true&custom_start={custom_start}&custom_end={custom_end}",
            api_key=current_api_key.get()
        )
        day = datetime.strptime(date_str, "%Y-%m-%d").date()
        await flow_reply(message, state, ui.exception_custom_saved(day, custom_start, custom_end, _today()))
    except Exception:
        await flow_reply(message, state, failure_screen("Не получилось сохранить исключение", _schedule_back()))
    await state.clear()


async def _show_exceptions(callback: CallbackQuery) -> None:
    try:
        exceptions = await api_request("GET", "/admin/schedule-exceptions/", api_key=current_api_key.get())
        await show(callback.message, ui.exceptions_list(exceptions, _today()))
    except Exception:
        await show(callback.message, failure_screen("Не получилось загрузить исключения", _schedule_back()))


@dp.callback_query(F.data == "admin_list_exceptions")
async def admin_list_exceptions(callback: CallbackQuery, state: FSMContext):
    """Показать список всех исключений"""
    await state.clear()
    await callback.answer()
    await _show_exceptions(callback)


@dp.callback_query(F.data.startswith("delete_exception_"))
async def delete_exception(callback: CallbackQuery):
    """Удаление исключения"""
    exception_id = int(callback.data.split("_")[2])

    try:
        await api_request("DELETE", f"/admin/schedule-exception/{exception_id}", api_key=current_api_key.get())
    except Exception:
        await callback.answer("Не получилось удалить", show_alert=True)
        return

    await callback.answer("Исключение удалено")
    await _show_exceptions(callback)
