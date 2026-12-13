import asyncio
import hashlib
import os
import socket
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import aiohttp
from aiogram.exceptions import TelegramNetworkError
from aiogram.types import BufferedInputFile
from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.config.gateway_config import gateway_config
from bot.db.models.analytics_report_delivery import AnalyticsReportDelivery
from bot.db.session import SessionFactory
from bot.utils.api import api_request
from bot.utils.logger import logger

COMPLETED_STREAM = "analytics.report.completed"
FAILED_STREAM = "analytics.report.failed"
STREAMS = (COMPLETED_STREAM, FAILED_STREAM)
CONSUMER_GROUP = "tg-gateway"
RECLAIM_IDLE_MS = 60_000
SENDING_TIMEOUT = timedelta(minutes=2)


class ReportDeliveryError(Exception):
    """A retryable failure before a Telegram document send is attempted."""


def api_key_fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


async def create_or_get_delivery(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    action_key: str,
    bot_tg_id: int,
    recipient_chat_id: int,
    api_key: str,
) -> tuple[AnalyticsReportDelivery, bool]:
    """Persist routing and retry identifiers before the report request is sent."""
    fingerprint = api_key_fingerprint(api_key)
    async with session_factory() as session:
        existing = await session.scalar(
            select(AnalyticsReportDelivery).where(
                AnalyticsReportDelivery.action_key == action_key
            )
        )
        if existing is not None:
            if (
                existing.bot_tg_id != bot_tg_id
                or existing.recipient_chat_id != recipient_chat_id
                or existing.api_key_fingerprint != fingerprint
            ):
                raise ValueError("Report action context does not match the stored action")
            return existing, False

        delivery = AnalyticsReportDelivery(
            id=str(uuid4()),
            action_key=action_key,
            idempotency_key=str(uuid4()),
            correlation_id=str(uuid4()),
            bot_tg_id=bot_tg_id,
            recipient_chat_id=recipient_chat_id,
            api_key_fingerprint=fingerprint,
            status="PENDING",
        )
        session.add(delivery)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            existing = await session.scalar(
                select(AnalyticsReportDelivery).where(
                    AnalyticsReportDelivery.action_key == action_key
                )
            )
            if existing is None:
                raise
            if (
                existing.bot_tg_id != bot_tg_id
                or existing.recipient_chat_id != recipient_chat_id
                or existing.api_key_fingerprint != fingerprint
            ):
                raise ValueError("Report action context does not match the stored action")
            return existing, False
        return delivery, True


async def attach_report_response(
    session_factory: async_sessionmaker[AsyncSession],
    correlation_id: str,
    report_id: str,
) -> AnalyticsReportDelivery:
    """Attach the HTTP result without losing an event already received by stream."""
    async with session_factory() as session:
        delivery = await session.scalar(
            select(AnalyticsReportDelivery).where(
                AnalyticsReportDelivery.correlation_id == correlation_id
            )
        )
        if delivery is None:
            raise LookupError("Report delivery context was not found")
        if delivery.report_id not in (None, report_id):
            raise ValueError("Correlation ID is already associated with another report")
        delivery.report_id = report_id
        await session.commit()
        return delivery


async def get_report_download_url(
    report_id: str, api_key: str, correlation_id: str
) -> str:
    response = await api_request(
        "GET",
        f"/api/v1/analytics/reports/{report_id}/download-url",
        api_key=api_key,
        headers={"X-Correlation-ID": correlation_id},
    )
    url = response.get("url") if isinstance(response, dict) else None
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise ReportDeliveryError("Analytics download URL response is invalid")
    return url


async def download_report(url: str) -> bytes:
    """Download the presigned object directly, without Gateway storage credentials."""
    try:
        timeout = aiohttp.ClientTimeout(total=60)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, allow_redirects=False) as response:
                if response.status != 200:
                    raise ReportDeliveryError(
                        f"Report object download returned HTTP {response.status}"
                    )
                return await response.read()
    except ReportDeliveryError:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        # Never include the presigned URL in exception text or logs.
        raise ReportDeliveryError("Report object download failed") from exc


def _as_text_fields(fields: dict[Any, Any]) -> dict[str, str]:
    return {
        key.decode() if isinstance(key, bytes) else str(key):
        value.decode() if isinstance(value, bytes) else str(value)
        for key, value in fields.items()
    }


async def _notify_failure(
    session_factory: async_sessionmaker[AsyncSession],
    delivery_id: str,
    bot: Any,
    recipient_chat_id: int,
    error_code: str,
) -> None:
    async with session_factory() as session, session.begin():
        claimed = await session.execute(
            update(AnalyticsReportDelivery)
            .where(
                AnalyticsReportDelivery.id == delivery_id,
                AnalyticsReportDelivery.failure_notified.is_(False),
            )
            .values(failure_notified=True)
        )
        if claimed.rowcount != 1:
            return

    try:
        await bot.send_message(
            chat_id=recipient_chat_id,
            text=(
                "❌ Не удалось сформировать CSV-отчёт"
                f" ({error_code}). Запустите новую выгрузку, чтобы попробовать ещё раз."
            ),
        )
    except Exception:  # noqa: BLE001 - reset the claim for any Telegram failure
        async with session_factory() as session, session.begin():
            await session.execute(
                update(AnalyticsReportDelivery)
                .where(
                    AnalyticsReportDelivery.id == delivery_id,
                    AnalyticsReportDelivery.failure_notified.is_(True),
                )
                .values(failure_notified=False)
            )
        raise


async def _resolve_delivery_bot(delivery: AnalyticsReportDelivery, bot_manager: Any):
    bot_token = bot_manager.get_token_by_tg_id(delivery.bot_tg_id)
    if bot_token is None:
        raise ReportDeliveryError("The report's Telegram bot is not registered")
    api_key = bot_manager.get_api_key(bot_token)
    if api_key_fingerprint(api_key) != delivery.api_key_fingerprint:
        raise ReportDeliveryError("The report's business credentials have changed")
    return await bot_manager.get_bot(bot_token), api_key


async def _claim_delivery(
    session_factory: async_sessionmaker[AsyncSession], report_id: str
) -> tuple[str | None, str | None]:
    """Claim exactly once immediately before calling Telegram's sendDocument."""
    now = datetime.now(timezone.utc)
    async with session_factory() as session:
        claimed = await session.execute(
            update(AnalyticsReportDelivery)
            .where(
                AnalyticsReportDelivery.report_id == report_id,
                AnalyticsReportDelivery.report_status == "COMPLETED",
                AnalyticsReportDelivery.status == "PENDING",
            )
            .values(status="SENDING", sending_started_at=now, updated_at=now)
        )
        await session.commit()
        if claimed.rowcount == 1:
            delivery = await session.scalar(
                select(AnalyticsReportDelivery).where(
                    AnalyticsReportDelivery.report_id == report_id
                )
            )
            return "CLAIMED", delivery.recipient_chat_id if delivery else None

        delivery = await session.scalar(
            select(AnalyticsReportDelivery).where(
                AnalyticsReportDelivery.report_id == report_id
            )
        )
        if delivery is None:
            return None, None
        if delivery.status == "SENDING" and delivery.sending_started_at:
            started_at = delivery.sending_started_at
            if started_at.tzinfo is None:
                started_at = started_at.replace(tzinfo=timezone.utc)
            if now - started_at > SENDING_TIMEOUT:
                delivery.status = "UNKNOWN"
                await session.commit()
                return "UNKNOWN", delivery.recipient_chat_id
        return delivery.status, delivery.recipient_chat_id


async def _set_delivery_status(
    session_factory: async_sessionmaker[AsyncSession],
    report_id: str,
    status: str,
    error_code: str | None = None,
) -> AnalyticsReportDelivery | None:
    async with session_factory() as session:
        delivery = await session.scalar(
            select(AnalyticsReportDelivery).where(
                AnalyticsReportDelivery.report_id == report_id
            )
        )
        if delivery is None:
            return None
        delivery.status = status
        delivery.error_code = error_code
        await session.commit()
        return delivery


async def deliver_completed_report(
    session_factory: async_sessionmaker[AsyncSession],
    report_id: str,
    bot_manager: Any,
) -> bool:
    async with session_factory() as session:
        delivery = await session.scalar(
            select(AnalyticsReportDelivery).where(
                AnalyticsReportDelivery.report_id == report_id
            )
        )
        if delivery is None or delivery.report_status != "COMPLETED":
            return True
        delivery_data = {
            "id": delivery.id,
            "report_id": report_id,
            "correlation_id": delivery.correlation_id,
            "recipient_chat_id": delivery.recipient_chat_id,
            "bot_tg_id": delivery.bot_tg_id,
            "api_key_fingerprint": delivery.api_key_fingerprint,
            "status": delivery.status,
            "sending_started_at": delivery.sending_started_at,
        }

    snapshot = AnalyticsReportDelivery(**delivery_data)
    bot, api_key = await _resolve_delivery_bot(snapshot, bot_manager)
    if snapshot.status == "SENDING":
        claim_status, recipient = await _claim_delivery(session_factory, report_id)
        if claim_status == "SENDING":
            return False
        if claim_status != "UNKNOWN" or recipient is None:
            return True
        await bot.send_message(
            chat_id=recipient,
            text=(
                "⚠️ Не удалось подтвердить отправку CSV-отчёта. "
                "Автоматически повторять отправку не будем; создайте новый отчёт."
            ),
        )
        return True
    if snapshot.status != "PENDING":
        return True

    url = await get_report_download_url(
        report_id, api_key, snapshot.correlation_id
    )
    contents = await download_report(url)

    claim_status, recipient = await _claim_delivery(session_factory, report_id)
    if claim_status != "CLAIMED" or recipient is None:
        if claim_status == "SENDING":
            return False
        if claim_status == "UNKNOWN" and recipient is not None:
            await bot.send_message(
                chat_id=recipient,
                text=(
                    "⚠️ Не удалось подтвердить отправку CSV-отчёта. "
                    "Автоматически повторять отправку не будем; создайте новый отчёт."
                ),
            )
        return True

    document = BufferedInputFile(contents, filename=f"appointments_{report_id}.csv")
    try:
        await bot.send_document(chat_id=recipient, document=document)
    except (asyncio.TimeoutError, TimeoutError, TelegramNetworkError):
        await _set_delivery_status(
            session_factory, report_id, "UNKNOWN", "TELEGRAM_DELIVERY_TIMEOUT"
        )
        try:
            await bot.send_message(
                chat_id=recipient,
                text=(
                    "⚠️ Не удалось подтвердить отправку CSV-отчёта. "
                    "Автоматически повторять отправку не будем; создайте новый отчёт."
                ),
            )
        except Exception:  # noqa: BLE001 - unclassified send outcomes are ambiguous
            logger.warning("analytics_report_unknown_notice_failed", report_id=report_id)
    except Exception:
        await _set_delivery_status(
            session_factory, report_id, "UNKNOWN", "TELEGRAM_DELIVERY_UNKNOWN"
        )
        try:
            await bot.send_message(
                chat_id=recipient,
                text=(
                    "⚠️ Не удалось подтвердить отправку CSV-отчёта. "
                    "Автоматически повторять отправку не будем; создайте новый отчёт."
                ),
            )
        except Exception:
            logger.warning("analytics_report_delivery_failure_notice_failed", report_id=report_id)
    else:
        await _set_delivery_status(session_factory, report_id, "SENT")
    return True


async def process_report_event(
    stream: str,
    raw_fields: dict[Any, Any],
    bot_manager: Any,
    session_factory: async_sessionmaker[AsyncSession] = SessionFactory,
) -> bool:
    fields = _as_text_fields(raw_fields)
    report_id = fields.get("report_id")
    correlation_id = fields.get("correlation_id")
    if not report_id or not correlation_id:
        raise ValueError("Analytics result event is missing its report identifiers")

    report_status = "COMPLETED" if stream == COMPLETED_STREAM else "FAILED"
    async with session_factory() as session:
        delivery = await session.scalar(
            select(AnalyticsReportDelivery).where(
                AnalyticsReportDelivery.correlation_id == correlation_id
            )
        )
        if delivery is None:
            delivery = await session.scalar(
                select(AnalyticsReportDelivery).where(
                    AnalyticsReportDelivery.report_id == report_id
                )
            )
        if delivery is None:
            raise LookupError("No persisted delivery context matches the result event")
        if delivery.report_id not in (None, report_id):
            raise ValueError("Result event conflicts with the persisted report ID")
        event_business_id = fields.get("business_id")
        if (
            delivery.business_id is not None
            and event_business_id is not None
            and delivery.business_id != event_business_id
        ):
            raise ValueError("Result event business does not match its delivery context")
        if delivery.report_status not in ("COMPLETED", "FAILED"):
            delivery.report_id = report_id
            delivery.business_id = event_business_id or delivery.business_id
            delivery.report_status = report_status
            delivery.error_code = fields.get("error_code") if report_status == "FAILED" else None
            if report_status == "FAILED":
                delivery.status = "FAILED"
        elif delivery.report_status != report_status:
            raise ValueError("Conflicting terminal events for the same report")
        await session.commit()
        delivery_id = delivery.id
        recipient = delivery.recipient_chat_id
        failure_notified = delivery.failure_notified
        error_code = delivery.error_code or "REPORT_FAILED"

    if report_status == "FAILED":
        if not failure_notified:
            bot, _ = await _resolve_delivery_bot(delivery, bot_manager)
            await _notify_failure(
                session_factory, delivery_id, bot, recipient, error_code
            )
        return True
    return await deliver_completed_report(session_factory, report_id, bot_manager)


async def _ensure_consumer_groups(redis: Redis) -> None:
    for stream in STREAMS:
        try:
            await redis.xgroup_create(stream, CONSUMER_GROUP, id="0-0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise


async def _consume_stream_entry(
    redis: Redis,
    stream: str,
    message_id: str,
    fields: dict[Any, Any],
    bot_manager: Any,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    try:
        ackable = await process_report_event(
            stream, fields, bot_manager, session_factory
        )
    except Exception as exc:
        logger.error(
            "analytics_report_event_processing_failed",
            stream=stream,
            message_id=message_id,
            error=str(exc),
        )
        return
    if not ackable:
        return
    await redis.xack(stream, CONSUMER_GROUP, message_id)


async def consume_analytics_report_events(
    bot_manager: Any,
    redis_url: str,
    session_factory: async_sessionmaker[AsyncSession] = SessionFactory,
) -> None:
    consumer = f"{socket.gethostname()}-{os.getpid()}"
    redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        backoff = 1
        while True:
            try:
                await _ensure_consumer_groups(redis)
                for stream in STREAMS:
                    reclaimed = await redis.xautoclaim(
                        stream,
                        CONSUMER_GROUP,
                        consumer,
                        min_idle_time=RECLAIM_IDLE_MS,
                        start_id="0-0",
                        count=10,
                    )
                    for message_id, fields in reclaimed[1]:
                        await _consume_stream_entry(
                            redis, stream, message_id, fields, bot_manager, session_factory
                        )

                messages = await redis.xreadgroup(
                    CONSUMER_GROUP,
                    consumer,
                    {stream: ">" for stream in STREAMS},
                    count=10,
                    block=5_000,
                )
                for stream, entries in messages:
                    for message_id, fields in entries:
                        await _consume_stream_entry(
                            redis, stream, message_id, fields, bot_manager, session_factory
                        )
                backoff = 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("analytics_report_consumer_error", error=str(exc))
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)
    finally:
        await redis.aclose()


def start_analytics_report_consumer(bot_manager: Any) -> asyncio.Task | None:
    redis_url = gateway_config.analytics_redis_url
    if not redis_url:
        logger.warning("analytics_report_consumer_disabled", reason="ANALYTICS_REDIS_URL is not configured")
        return None
    return asyncio.create_task(consume_analytics_report_events(bot_manager, redis_url))
