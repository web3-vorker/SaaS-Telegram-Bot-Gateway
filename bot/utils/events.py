import asyncio
from datetime import datetime, timedelta, timezone

from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey

from bot.config.config import bot_config
from bot.init_bot import dp
from bot.ui import notify
from bot.utils.api import APIRequestError, SubscriptionInactiveError, api_request
from bot.utils.logger import logger
from bot.utils.time_utils import format_time_for_display


def _time_display(payload: dict, timezone_offset: int | None) -> str:
    """Время из UTC в локальное с учётом смещения."""
    time_str = payload.get("time", "N/A")
    if time_str == "N/A":
        return "N/A"
    return format_time_for_display(
        time_str,
        bot_config.utc_offset_hours if timezone_offset is None else timezone_offset,
    )


def _start_time_display(start_time: str, timezone_offset: int | None) -> tuple[str, str] | None:
    local_start = _event_local_datetime(start_time, timezone_offset)
    if local_start is None:
        return None
    return local_start.strftime("%d.%m.%Y"), local_start.strftime("%H:%M")


def _period_display(
    start_time: str,
    end_time: str | None,
    timezone_offset: int | None,
) -> str | None:
    start = _event_local_datetime(start_time, timezone_offset)
    if start is None:
        return None
    if not end_time:
        return start.strftime("%d.%m.%Y %H:%M")
    end = _event_local_datetime(end_time, timezone_offset)
    if end is None:
        return None
    if start.date() == end.date():
        return f"{start:%d.%m.%Y %H:%M}–{end:%H:%M}"
    return f"{start:%d.%m.%Y %H:%M}–{end:%d.%m.%Y %H:%M}"


def _event_local_datetime(value: str, timezone_offset: int | None) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        event_time = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if event_time.tzinfo is not None:
        event_time = event_time.astimezone(timezone.utc).replace(tzinfo=None)
    offset = bot_config.utc_offset_hours if timezone_offset is None else timezone_offset
    return event_time + timedelta(hours=offset)


async def _deliver(
    bot,
    event: dict,
    chat_id,
    text: str,
    markup=None,
    parse_mode="HTML",
    what: str = "событие",
) -> bool:
    """Отправить сообщение; событие будет отмечено после обработки batch."""
    try:
        await bot.send_message(chat_id=chat_id, text=text, reply_markup=markup, parse_mode=parse_mode)
        logger.info(f"Отправлено {what} {event['id']} получателю {chat_id}")
        return True
    except TelegramAPIError as e:
        logger.error(f"Ошибка отправки ({what}) {event['id']} получателю {chat_id}: {e}")
        return False


def _client_state(bot, client_tg_id: int) -> FSMContext:
    return FSMContext(
        storage=dp.storage,
        key=StorageKey(bot_id=bot.id, chat_id=client_tg_id, user_id=client_tg_id),
    )


async def _mark_sent(event_ids: list[int], api_key: str) -> bool:
    if not event_ids:
        return True

    try:
        result = await api_request(
            "POST",
            "/api/v1/events/mark-sent/",
            data={"event_ids": event_ids},
            api_key=api_key,
        )
        marked_ids = result.get("event_ids") if isinstance(result, dict) else None
        if not isinstance(marked_ids, list) or set(marked_ids) != set(event_ids):
            logger.error(
                "event_mark_sent_incomplete",
                requested_event_ids=event_ids,
                marked_event_ids=marked_ids,
            )
            return False
        return True
    except (APIRequestError, SubscriptionInactiveError) as exc:
        logger.error("event_mark_sent_failed", event_ids=event_ids, error=str(exc))
        return False


async def _deliver_review_request(event: dict, bot, payload: dict) -> bool:
    client_tg_id = payload.get("client_tg_id")
    appointment_id = event.get("appointment_id")
    event_id = event.get("id")
    text = payload.get("text")
    endpoint = payload.get("review_endpoint")
    if (
        not isinstance(client_tg_id, int)
        or client_tg_id <= 0
        or not isinstance(appointment_id, int)
        or not isinstance(event_id, int)
        or not isinstance(text, str)
        or endpoint != "/api/v1/reviews/"
    ):
        logger.warning("invalid_review_request_event", event_id=event_id)
        return False

    state = _client_state(bot, client_tg_id)
    saved = await state.get_data()
    delivered_events = saved.get("review_events") or {}
    if str(event_id) in delivered_events:
        return True

    try:
        prompt = await bot.send_message(
            chat_id=client_tg_id,
            text=f"{text}\n\nОтветьте на это сообщение своим отзывом.",
            reply_markup=notify.review_request_markup(appointment_id),
            parse_mode=None,
        )
    except TelegramAPIError as exc:
        logger.error(
            "review_request_delivery_failed",
            event_id=event_id,
            client_tg_id=client_tg_id,
            error=str(exc),
        )
        return False

    pending = dict(saved.get("pending_reviews") or {})
    pending[str(prompt.message_id)] = {
        "appointment_id": appointment_id,
        "client_tg_id": client_tg_id,
        "review_endpoint": endpoint,
    }
    if len(pending) > 20:
        for key in list(pending)[:len(pending) - 20]:
            pending.pop(key, None)
    delivered_events[str(event_id)] = prompt.message_id
    if len(delivered_events) > 50:
        for key in list(delivered_events)[:len(delivered_events) - 50]:
            delivered_events.pop(key, None)
    await state.update_data(pending_reviews=pending, review_events=delivered_events)
    return True


async def process_event(
    event: dict,
    bot,
    timezone_offset: int | None = None,
) -> bool:
    """Обработка событий из backend"""
    payload = event.get("payload") or {}
    event_type = event.get("type")
    admin_username = getattr(bot_config, "admin_username", None)

    # Напоминание клиенту (текст приходит из backend как есть)
    if event_type == "appointment_reminder":
        client_tg_id = payload.get("client_tg_id")
        text = payload.get("text")

        if not client_tg_id or not text:
            logger.warning(f"Пропускаем событие с некорректным payload: {event}")
            return False

        return await _deliver(
            bot,
            event,
            client_tg_id,
            text,
            markup=notify.reminder_client_markup(payload.get("inline_keyboard")),
            parse_mode=None,
            what="напоминание",
        )

    elif event_type == "review_request":
        return await _deliver_review_request(event, bot, payload)

    # Владельцу: новая запись
    elif event_type == "new_appointment":
        owner_tg_id = payload.get("owner_tg_id")
        if not owner_tg_id:
            logger.warning(f"Пропускаем событие new_appointment без owner_tg_id: {event}")
            return False
        scr = notify.new_appointment_owner(payload, _time_display(payload, timezone_offset))
        return await _deliver(bot, event, owner_tg_id, scr.text, scr.markup, what="уведомление о новой записи")

    # Владельцу: клиент перенёс запись на другое время.
    elif event_type == "rescheduled_appointment_by_client":
        owner_tg_id = payload.get("owner_tg_id")
        previous_time = _period_display(
            payload.get("previous_start_time", ""),
            payload.get("previous_end_time"),
            timezone_offset,
        )
        new_time = _period_display(
            payload.get("start_time", ""),
            payload.get("end_time"),
            timezone_offset,
        )
        if (
            type(event.get("id")) is not int
            or event["id"] <= 0
            or type(owner_tg_id) is not int
            or owner_tg_id <= 0
            or not isinstance(previous_time, str)
            or not isinstance(new_time, str)
        ):
            logger.warning(
                "invalid_rescheduled_appointment_event",
                event_id=event.get("id"),
            )
            return False
        scr = notify.rescheduled_appointment_owner(
            payload,
            previous_time,
            new_time,
        )
        return await _deliver(
            bot,
            event,
            owner_tg_id,
            scr.text,
            scr.markup,
            what="уведомление о переносе записи",
        )

    # Владельцу: клиент отменил запись
    elif event_type == "cancelled_appointment_by_client":
        owner_tg_id = payload.get("owner_tg_id")
        if not owner_tg_id:
            logger.warning(f"Пропускаем событие cancelled_appointment_by_client без owner_tg_id: {event}")
            return False
        scr = notify.cancelled_by_client_owner(payload, _time_display(payload, timezone_offset))
        return await _deliver(bot, event, owner_tg_id, scr.text, scr.markup, what="уведомление об отмене клиентом")

    # Клиенту: админ отменил запись
    elif event_type == "cancelled_appointment_by_admin":
        client_tg_id = payload.get("client_tg_id")
        if not client_tg_id:
            logger.warning(f"Пропускаем событие cancelled_appointment_by_admin без client_tg_id: {event}")
            return False
        scr = notify.cancelled_by_admin_client(payload, _time_display(payload, timezone_offset))
        return await _deliver(bot, event, client_tg_id, scr.text, scr.markup, what="уведомление об отмене администратором")

    # Клиенту: сотрудник стал недоступен, предложить повторную запись на ту же услугу.
    elif event_type == "staff_unavailable_appointment":
        client_tg_id = payload.get("client_tg_id")
        service_id = payload.get("service_id")
        service_name = payload.get("service_name")
        staff_name = payload.get("staff_name")
        start_time = payload.get("start_time")
        event_id = event.get("id")
        when = _start_time_display(start_time, timezone_offset) if isinstance(start_time, str) else None
        if (
            type(event_id) is not int
            or event_id <= 0
            or type(client_tg_id) is not int
            or client_tg_id <= 0
            or type(service_id) is not int
            or service_id <= 0
            or not isinstance(service_name, str)
            or not service_name.strip()
            or not isinstance(staff_name, str)
            or not staff_name.strip()
            or when is None
        ):
            logger.warning("invalid_staff_unavailable_appointment_event", event_id=event_id)
            return False
        appointment_payload = {
            "service_id": service_id,
            "service_name": service_name,
            "staff_name": staff_name,
        }
        scr = notify.staff_unavailable_client(appointment_payload, *when)
        return await _deliver(
            bot,
            event,
            client_tg_id,
            scr.text,
            scr.markup,
            what="уведомление о недоступности сотрудника",
        )

    # Владельцу: подписка скоро истекает
    elif event_type == "subscription_expiring_soon":
        owner_tg_id = payload.get("owner_tg_id")
        if not owner_tg_id:
            logger.warning(f"Пропускаем событие subscription_expiring_soon без owner_tg_id: {event}")
            return False

        expires_at_raw = payload.get("expires_at")
        expires_at_text = "—"
        if expires_at_raw:
            try:
                expires_at_text = datetime.fromisoformat(expires_at_raw).strftime("%d.%m.%Y %H:%M")
            except ValueError:
                expires_at_text = expires_at_raw

        scr = notify.subscription_expiring_owner(
            expires_at_text, payload.get("subscription_plan"), payload.get("days_left"), admin_username,
        )
        return await _deliver(bot, event, owner_tg_id, scr.text, scr.markup, what="уведомление о скором окончании подписки")

    # Владельцу: подписка истекла
    elif event_type == "subscription_expired":
        owner_tg_id = payload.get("owner_tg_id")
        if not owner_tg_id:
            logger.warning(f"Пропускаем событие subscription_expired без owner_tg_id: {event}")
            return False
        scr = notify.subscription_expired_owner(
            payload.get("expired_at"), payload.get("subscription_plan"), admin_username,
        )
        return await _deliver(bot, event, owner_tg_id, scr.text, scr.markup, what="уведомление об истёкшей подписке")

    else:
        logger.warning(f"Неизвестный тип события: {event_type}")
        return False


async def poll_events(bot_manager):
    """Опрос событий из backend для всех ботов"""
    EVENT_POLL_INTERVAL = bot_config.event_poll_interval
    
    while True:
        for bot_token in bot_manager.get_registered_tokens():
            try:
                api_key = bot_manager.get_api_key(bot_token)
                events = await api_request(
                    "GET",
                    "/api/v1/events/",
                    params={"limit": 1000},
                    api_key=api_key,
                )
                if isinstance(events, list):
                    bot = await bot_manager.get_bot(bot_token)
                    delivered_event_ids = []
                    for event in events:
                        try:
                            delivered = await process_event(
                                event,
                                bot,
                                bot_manager.get_timezone_offset(bot_token),
                            )
                        except (
                            APIRequestError,
                            TelegramAPIError,
                            KeyError,
                            TypeError,
                            ValueError,
                        ) as e:
                            logger.error(
                                f"Ошибка обработки события {event.get('id')}: {e}"
                            )
                            continue

                        event_id = event.get("id")
                        if delivered and type(event_id) is int and event_id > 0:
                            delivered_event_ids.append(event_id)
                    await _mark_sent(delivered_event_ids, api_key)
            except SubscriptionInactiveError:
                logger.info("Подписка неактивна для бота", bot_token=bot_token)
            except (
                APIRequestError,
                TelegramAPIError,
                KeyError,
                TypeError,
                ValueError,
            ) as e:
                logger.error(f"Ошибка получения событий для бота {bot_token}: {e}")
        await asyncio.sleep(EVENT_POLL_INTERVAL)
