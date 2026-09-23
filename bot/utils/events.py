import asyncio
import html
from datetime import datetime, timedelta

from bot.config.config import bot_config
from bot.utils.logger import logger
from bot.utils.api import api_request, SubscriptionInactiveError
from bot.utils.time_utils import format_time_for_display
from bot.keyboards.admin import get_renew_subscription


async def process_event(event: dict, bot, api_key: str, timezone_offset: int | None = None):
    """Обработка событий из backend"""
    payload = event.get("payload") or {}
    event_type = event.get("type")

    def safe(value) -> str:
        return html.escape(str(value if value is not None else "N/A"))
    
    # Обработка событий для клиентов (напоминания)
    if event_type == "appointment_reminder":
        client_tg_id = payload.get("client_tg_id")
        text = payload.get("text")

        if not client_tg_id or not text:
            logger.warning(f"Пропускаем событие с некорректным payload: {event}")
            return

        try:
            await bot.send_message(chat_id=client_tg_id, text=text)
            logger.info(f"Отправлено событие {event['id']} клиенту {client_tg_id}")
            try:
                await api_request("POST", f"/api/v1/events/{event['id']}/mark-sent/", api_key=api_key)
            except SubscriptionInactiveError:
                logger.info(f"Подписка неактивна, не удалось пометить событие {event['id']} как отправленное")
        except Exception as e:
            logger.error(f"Ошибка отправки события {event['id']} клиенту {client_tg_id}: {e}")
    
    # Обработка событий для владельцев бизнеса (новые записи)
    elif event_type == "new_appointment":
        owner_tg_id = payload.get("owner_tg_id")
        if not owner_tg_id:
            logger.warning(f"Пропускаем событие new_appointment без owner_tg_id: {event}")
            return
        
        # Преобразуем время из UTC в локальное с учетом смещения
        time_str = payload.get('time', 'N/A')
        if time_str != 'N/A':
            time_display = format_time_for_display(
                time_str,
                bot_config.utc_offset_hours if timezone_offset is None else timezone_offset,
            )
        else:
            time_display = 'N/A'

        
        message = (
            f"🆕 <b>Новая запись!</b>\n\n"
            f"👤 Клиент: {safe(payload.get('client_name'))}\n"
            f"✂️ Услуга: {safe(payload.get('service_name'))}\n"
            f"👨‍💼 Сотрудник: {safe(payload.get('staff_name'))}\n"
            f"📅 Дата: {safe(payload.get('date'))}\n"
            f"⏰ Время: {time_display}\n"
        )
        
        try:
            await bot.send_message(chat_id=owner_tg_id, text=message, parse_mode="HTML")
            logger.info(f"Отправлено уведомление о новой запись владельцу {owner_tg_id}")
            try:
                await api_request("POST", f"/api/v1/events/{event['id']}/mark-sent/", api_key=api_key)
            except SubscriptionInactiveError:
                logger.info(f"Подписка неактивна, не удалось пометить событие {event['id']} как отправленное")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления о новой записи владельцу {owner_tg_id}: {e}")
    
    # Обработка событий для владельцев бизнеса (клиент отменил запись)
    elif event_type == "cancelled_appointment_by_client":
        owner_tg_id = payload.get("owner_tg_id")
        if not owner_tg_id:
            logger.warning(f"Пропускаем событие cancelled_appointment_by_client без owner_tg_id: {event}")
            return
        
        # Преобразуем время из UTC в локальное с учетом смещения
        time_str = payload.get('time', 'N/A')
        if time_str != 'N/A':
            time_display = format_time_for_display(
                time_str,
                bot_config.utc_offset_hours if timezone_offset is None else timezone_offset,
            )
        else:
            time_display = 'N/A'
        
        message = (
            f"❌ <b>Запись отменена клиентом</b>\n\n"
            f"👤 Клиент: {safe(payload.get('client_name'))}\n"
            f"💼 Услуга: {safe(payload.get('service_name'))}\n"
            f"✂️ Мастер: {safe(payload.get('staff_name'))}\n"
            f"📅 Дата: {safe(payload.get('date'))}\n"
            f"⏰ Время: {time_display}"
        )
        
        try:
            await bot.send_message(chat_id=owner_tg_id, text=message, parse_mode="HTML")
            logger.info(f"Отправлено уведомление об отмене записи клиентом владельцу {owner_tg_id}")
            try:
                await api_request("POST", f"/api/v1/events/{event['id']}/mark-sent/", api_key=api_key)
            except SubscriptionInactiveError:
                logger.info(f"Подписка неактивна, не удалось пометить событие {event['id']} как отправленное")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления об отмене записи владельцу {owner_tg_id}: {e}")
    
    # Обработка событий для клиентов (админ отменил запись)
    elif event_type == "cancelled_appointment_by_admin":
        client_tg_id = payload.get("client_tg_id")
        if not client_tg_id:
            logger.warning(f"Пропускаем событие cancelled_appointment_by_admin без client_tg_id: {event}")
            return
        
        # Преобразуем время из UTC в локальное с учетом смещения
        time_str = payload.get('time', 'N/A')
        if time_str != 'N/A':
            time_display = format_time_for_display(
                time_str,
                bot_config.utc_offset_hours if timezone_offset is None else timezone_offset,
            )
        else:
            time_display = 'N/A'

        message = (
            f"❌ <b>Ваша запись отменена</b>\n\n"
            f"📅 Дата: {safe(payload.get('date'))}\n"
            f"⏰ Время: {time_display}\n"
            f"💼 Услуга: {safe(payload.get('service_name'))}\n"
            f"✂️ Мастер: {safe(payload.get('staff_name'))}\n\n"
            f"Если у вас есть вопросы, свяжитесь с нами."
        )
        
        try:
            await bot.send_message(chat_id=client_tg_id, text=message, parse_mode="HTML")
            logger.info(f"Отправлено уведомление об отмене записи администратором клиенту {client_tg_id}")
            try:
                await api_request("POST", f"/api/v1/events/{event['id']}/mark-sent/", api_key=api_key)
            except SubscriptionInactiveError:
                logger.info(f"Подписка неактивна, не удалось пометить событие {event['id']} как отправленное")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления об отмене записи клиенту {client_tg_id}: {e}")

    # Обработка событий для владельцев бизнеса (предупреждение о истечении подписки)
    elif event_type == "subscription_expiring_soon":
        owner_tg_id = payload.get("owner_tg_id")
        if not owner_tg_id:
            logger.warning(f"Пропускаем событие subscription_expiring_soon без owner_tg_id: {event}")
            return
        
        expires_at_raw = payload.get("expires_at")
        expires_at_text = "N/A"

        if expires_at_raw:
            try:
                expires_at_dt = datetime.fromisoformat(expires_at_raw)
                expires_at_text = expires_at_dt.strftime("%d.%m.%Y %H:%M")
            except ValueError:
                expires_at_text = expires_at_raw

        message = (
            f"⚠️ <b>Подписка скоро истекает</b>\n\n"
            f"📅 Дата истечения: {safe(expires_at_text)}\n"
            f"💼 План: {safe(payload.get('subscription_plan'))}\n\n"
            f"⏳ Осталось всего {safe(payload.get('days_left'))} дней до истечения подписки.\n"
            f"Пожалуйста, продлите подписку, чтобы не потерять доступ к функциям."
        )

        keyboard = get_renew_subscription()

        try:
            await bot.send_message(chat_id=owner_tg_id, text=message, reply_markup=keyboard, parse_mode="HTML")
            logger.info(f"Отправлено уведомление о скоро истекающей подписке владельцу {owner_tg_id}")
            try:
                await api_request("POST", f"/api/v1/events/{event['id']}/mark-sent/", api_key=api_key)
            except SubscriptionInactiveError:
                logger.info(f"Подписка неактивна, не удалось пометить событие {event['id']} как отправленное")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления о скоро истекающей подписке владельцу {owner_tg_id}: {e}")

    # Обработка событий для владельцев бизнеса (подписка истекла)
    elif event_type == "subscription_expired":
        owner_tg_id = payload.get("owner_tg_id")
        if not owner_tg_id:
            logger.warning(f"Пропускаем событие subscription_expired без owner_tg_id: {event}")
            return

        message = (
            f"❌ <b>Подписка истекла</b>\n\n"
            f"📅 Дата истечения: {safe(payload.get('expired_at'))}\n"
            f"💼 План: {safe(payload.get('subscription_plan'))}\n\n"
            f"Пожалуйста, продлите подписку, чтобы не потерять доступ к функциям."
        )

        keyboard = get_renew_subscription()

        try:
            await bot.send_message(chat_id=owner_tg_id, text=message, reply_markup=keyboard, parse_mode="HTML")
            logger.info(f"Отправлено уведомление о истекшей подписке владельцу {owner_tg_id}")
            try:
                await api_request("POST", f"/api/v1/events/{event['id']}/mark-sent/", api_key=api_key)
            except SubscriptionInactiveError:
                logger.info(f"Подписка неактивна, не удалось пометить событие {event['id']} как отправленное")
        except Exception as e:
            logger.error(f"Ошибка отправки уведомления о истекшей подписке владельцу {owner_tg_id}: {e}")

    else:
        logger.warning(f"Неизвестный тип события: {event_type}")



async def poll_events(bot_manager):
    """Опрос событий из backend для всех ботов"""
    EVENT_POLL_INTERVAL = bot_config.event_poll_interval
    
    while True:
        for bot_token in bot_manager.get_registered_tokens():
            try:
                api_key = bot_manager.get_api_key(bot_token)
                events = await api_request("GET", "/api/v1/events/", api_key=api_key)
                if isinstance(events, list):
                    bot = await bot_manager.get_bot(bot_token)
                    for event in events:
                        await process_event(
                            event,
                            bot,
                            api_key,
                            bot_manager.get_timezone_offset(bot_token),
                        )
            except SubscriptionInactiveError:
                logger.info("Подписка неактивна для бота", bot_token=bot_token)
            except Exception as e:
                logger.error(f"Ошибка получения событий для бота {bot_token}: {e}")
        await asyncio.sleep(EVENT_POLL_INTERVAL)
