import html
from uuid import uuid4

from aiogram import F
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from bot.bot_manager import bot_manager
from bot.db.session import SessionFactory
from bot.init_bot import dp
from bot.services.analytics_reports import (
    attach_report_response,
    create_or_get_delivery,
    deliver_completed_report,
)
from bot.utils.api import APIRequestError, api_request, get_client_profile
from bot.utils.context import current_api_key
from bot.utils.logger import logger


ANALYTICS_METRICS = {
    "appointments": ("Записи", "/api/v1/analytics/appointments/"),
    "staff-load": ("Загрузка сотрудников", "/api/v1/analytics/staff-load/"),
    "revenue": ("Выручка", "/api/v1/analytics/revenue/"),
    "services": ("Популярность услуг", "/api/v1/analytics/services/"),
    "clients": ("Клиенты", "/api/v1/analytics/clients/"),
    "new-clients": ("Новые клиенты", "/api/v1/analytics/clients/new/"),
}


def analytics_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📋 Записи", callback_data="analytics:appointments"),
                InlineKeyboardButton(text="👥 Загрузка", callback_data="analytics:staff-load"),
            ],
            [
                InlineKeyboardButton(text="💰 Выручка", callback_data="analytics:revenue"),
                InlineKeyboardButton(text="✂️ Услуги", callback_data="analytics:services"),
            ],
            [
                InlineKeyboardButton(text="👤 Клиенты", callback_data="analytics:clients"),
                InlineKeyboardButton(text="🆕 Новые клиенты", callback_data="analytics:new-clients"),
            ],
            [InlineKeyboardButton(text="📥 CSV записей", callback_data="analytics:csv")],
        ]
    )


async def _authorize_owner(user, api_key: str | None) -> bool:
    if user is None or not api_key:
        return False
    profile = await get_client_profile(user.id, user.first_name or "")
    return bool(profile.get("is_owner"))


def _safe(value) -> str:
    return html.escape(str(value if value is not None else "—"))


def _period_text(data: dict) -> str:
    period = data.get("period")
    if isinstance(period, dict):
        start = period.get("from_date", period.get("start", ""))
        end = period.get("to_date", period.get("end", ""))
        if start or end:
            return f"{_safe(start)} — {_safe(end)}"
    return _safe(period) if period else "за последние 30 дней"


def _format_metric(label: str, data: dict) -> str:
    lines = [f"<b>{_safe(label)}</b>", f"Период: {_period_text(data)}", ""]
    if label == "Записи":
        lines.append(f"Всего: <b>{_safe(data.get('total'))}</b>")
        for status, count in (data.get("status_counts") or {}).items():
            lines.append(f"• {_safe(status)}: {_safe(count)}")
        popular = data.get("popular_times") or []
        if popular:
            lines.extend(["", "<b>Популярное время</b>"])
            for item in popular[:5]:
                lines.append(
                    f"• {_safe(item.get('weekday'))}, {_safe(item.get('hour'))}:00 "
                    f"— {_safe(item.get('appointments'))}"
                )
    elif label == "Загрузка сотрудников":
        items = data.get("items") or []
        if not items:
            lines.append("Нет данных за выбранный период.")
        for item in items[:10]:
            lines.append(
                f"• {_safe(item.get('name'))}: {_safe(item.get('appointments'))} записей, "
                f"{_safe(item.get('busy_minutes'))} мин."
            )
    elif label == "Выручка":
        lines.append(
            f"Выручка: <b>{_safe(data.get('revenue'))}</b> · "
            f"завершённых записей: {_safe(data.get('appointments'))}"
        )
        for heading, key, name_key in (
            ("По сотрудникам", "by_staff", "name"),
            ("По услугам", "by_service", "name"),
        ):
            items = data.get(key) or []
            if items:
                lines.extend(["", f"<b>{heading}</b>"])
                for item in items[:5]:
                    lines.append(
                        f"• {_safe(item.get(name_key))}: {_safe(item.get('revenue'))} "
                        f"({_safe(item.get('appointments'))} записей)"
                    )
    elif label == "Популярность услуг":
        items = data.get("items") or []
        if not items:
            lines.append("Нет данных за выбранный период.")
        for item in items[:10]:
            lines.append(
                f"• {_safe(item.get('name'))}: {_safe(item.get('appointments'))} записей, "
                f"{_safe(item.get('completed_appointments'))} завершено, "
                f"{_safe(item.get('revenue'))} выручки"
            )
    elif label == "Клиенты":
        for fields, title in (
            (("total", "total_clients"), "Всего клиентов"),
            (("new", "new_clients"), "Новых клиентов"),
            (("active", "active_clients"), "Активных"),
            (("returning", "returning_clients"), "Вернувшихся"),
            (("repeat_rate_percent", "repeat_rate"), "Доля повторных, %"),
        ):
            value = next((data[field] for field in fields if field in data), None)
            if value is not None:
                lines.append(f"• {title}: {_safe(value)}")
        items = data.get("items") or data.get("clients") or []
        if items:
            lines.extend(["", "<b>Клиенты</b>"])
            for item in items[:5]:
                lines.append(f"• {_safe(item.get('client_name', item.get('name')))}")
    else:
        lines.append(f"Новых клиентов: <b>{_safe(data.get('new_clients'))}</b>")
    return "\n".join(lines)


def _validate_metric_payload(action: str, data) -> dict:
    required = {
        "appointments": {"period", "status_counts", "total", "popular_times"},
        "staff-load": {"period", "items"},
        "revenue": {"period", "appointments", "revenue", "by_staff", "by_service"},
        "services": {"period", "items"},
        "clients": {"period"},
        "new-clients": {"period", "new_clients"},
    }
    if not isinstance(data, dict) or not required[action].issubset(data):
        raise ValueError("Analytics response does not match the API contract")
    if action == "clients":
        count_fields = (
            ("total", "total_clients"),
            ("new", "new_clients"),
            ("active", "active_clients"),
            ("returning", "returning_clients"),
        )
        if any(not any(field in data for field in aliases) for aliases in count_fields):
            raise ValueError("Analytics client response is missing count fields")
        if not any(field in data for field in ("items", "clients")):
            raise ValueError("Analytics client response is missing the client list")
        if not any(field in data for field in ("repeat_rate_percent", "repeat_rate")):
            raise ValueError("Analytics client response is missing its repeat rate")
    return data


async def _owner_check_or_reply(user, api_key: str | None, responder) -> bool:
    try:
        authorized = await _authorize_owner(user, api_key)
    except Exception:
        logger.warning("analytics_owner_check_failed")
        await responder("Не удалось проверить права владельца. Попробуйте позже.")
        return False
    if not authorized:
        await responder("❌ Аналитика доступна только владельцу бизнеса.")
        return False
    return True


@dp.message(Command("analytics"))
async def analytics_menu(message: Message):
    api_key = current_api_key.get()
    if not await _owner_check_or_reply(
        message.from_user, api_key, message.answer
    ):
        return
    await message.answer(
        "📊 <b>Аналитика бизнеса</b>\nПериод по умолчанию — последние 30 дней.",
        reply_markup=analytics_keyboard(),
        parse_mode="HTML",
    )


@dp.message(Command("analytics_csv"))
async def analytics_csv_command(message: Message):
    api_key = current_api_key.get()
    if not await _owner_check_or_reply(
        message.from_user, api_key, message.answer
    ):
        return
    bot_id = message.bot.id
    action_key = f"csv:{bot_id}:message:{message.message_id}"
    await _request_csv(
        message,
        api_key,
        action_key,
        recipient_chat_id=message.chat.id,
    )


@dp.callback_query(F.data.startswith("analytics:"))
async def analytics_action(callback: CallbackQuery):
    await callback.answer()
    api_key = current_api_key.get()
    if callback.message is None:
        return
    if not await _owner_check_or_reply(
        callback.from_user, api_key, callback.message.answer
    ):
        return

    action = callback.data.split(":", maxsplit=1)[1]
    if action == "menu":
        await callback.message.answer(
            "📊 <b>Аналитика бизнеса</b>\nПериод по умолчанию — последние 30 дней.",
            reply_markup=analytics_keyboard(),
            parse_mode="HTML",
        )
        return
    if action == "csv":
        await _request_csv(
            callback.message,
            api_key,
            f"csv:{callback.bot.id}:callback:{callback.id}",
            recipient_chat_id=callback.message.chat.id,
        )
        return
    metric = ANALYTICS_METRICS.get(action)
    if metric is None:
        return
    label, endpoint = metric
    try:
        result = await api_request(
            "GET",
            endpoint,
            api_key=api_key,
            headers={"X-Correlation-ID": str(uuid4())},
        )
        text = _format_metric(label, _validate_metric_payload(action, result))
    except Exception:
        logger.warning("analytics_request_failed", metric=action)
        if callback.message:
            await callback.message.answer(
                "❌ Не удалось получить аналитику. Попробуйте позже."
            )
        return
    if callback.message:
        await callback.message.answer(
            text,
            parse_mode="HTML",
            reply_markup=analytics_keyboard(),
        )


async def _request_csv(message, api_key: str | None, action_key: str, recipient_chat_id: int):
    if not api_key:
        await message.answer("Не настроен ключ доступа к аналитике.")
        return
    try:
        delivery, _ = await create_or_get_delivery(
            SessionFactory,
            action_key=action_key,
            bot_tg_id=message.bot.id,
            recipient_chat_id=recipient_chat_id,
            api_key=api_key,
        )
    except Exception:
        logger.exception("analytics_report_context_persistence_failed")
        await message.answer("❌ Не удалось подготовить доставку отчёта. Попробуйте позже.")
        return

    if delivery.report_id or delivery.report_status in ("COMPLETED", "FAILED"):
        await message.answer(
            "Этот запрос уже обработан. Для новой выгрузки нажмите «CSV записей» ещё раз."
        )
        return

    body = {"report_type": "appointments_csv"}
    headers = {
        "Idempotency-Key": delivery.idempotency_key,
        "X-Correlation-ID": delivery.correlation_id,
    }
    response = None
    for attempt in range(2):
        try:
            response = await api_request(
                "POST",
                "/api/v1/analytics/reports",
                data=body,
                api_key=api_key,
                headers=headers,
                expected_statuses=(202,),
            )
            break
        except APIRequestError as exc:
            if attempt == 0 and exc.code in {
                "TIMEOUT",
                "CONNECTION_ERROR",
                "CLIENT_ERROR",
                "SERVER_ERROR",
            }:
                continue
            logger.warning(
                "analytics_report_request_failed",
                correlation_id=delivery.correlation_id,
                error_code=exc.code,
            )
            await message.answer("❌ Не удалось создать отчёт. Попробуйте позже.")
            return
        except Exception:
            logger.warning(
                "analytics_report_request_failed",
                correlation_id=delivery.correlation_id,
            )
            await message.answer("❌ Не удалось создать отчёт. Попробуйте позже.")
            return

    report_id = response.get("report_id") if isinstance(response, dict) else None
    if not report_id:
        logger.error(
            "analytics_report_response_missing_id",
            correlation_id=delivery.correlation_id,
        )
        await message.answer("❌ Сервис не вернул идентификатор отчёта.")
        return
    try:
        updated = await attach_report_response(
            SessionFactory,
            delivery.correlation_id,
            str(report_id),
        )
    except Exception:
        logger.exception(
            "analytics_report_response_persistence_failed",
            correlation_id=delivery.correlation_id,
        )
        await message.answer(
            "Отчёт принят, но не удалось обновить его состояние. "
            "Не запускайте повторно; доставка проверяется автоматически."
        )
        return

    if updated.report_status == "COMPLETED":
        try:
            await deliver_completed_report(
                SessionFactory,
                str(report_id),
                bot_manager,
            )
        except Exception as exc:
            logger.warning(
                "analytics_early_report_delivery_deferred",
                report_id=str(report_id),
                error=str(exc),
            )
    await message.answer("⏳ CSV-отчёт формируется. Файл придёт сюда автоматически.")
