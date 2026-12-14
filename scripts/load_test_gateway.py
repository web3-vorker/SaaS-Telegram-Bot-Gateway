"""Synthetic, no-network load test for the Gateway's Telegram update path.

Example: python scripts/load_test_gateway.py --bots 100 --rps 100 --duration 20
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot
from aiogram.types import CallbackQuery, Chat, Message, Update, User

PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import bot.gateway as gateway  # noqa: E402
from bot.bot_manager import BotInfo, bot_manager  # noqa: E402
from bot.handlers import client as client_handlers  # noqa: E402
from bot.utils.logger import logger  # noqa: E402
from bot.utils import api as api_utils  # noqa: E402


class SyntheticPollingBot:
    """Local replacement for Telegram long polling; it never makes HTTP calls."""

    def __init__(self, batch_size: int) -> None:
        self._updates: asyncio.Queue[Update] = asyncio.Queue()
        self._batch_size = batch_size

    async def get_updates(self, *, offset: int, timeout: int, allowed_updates: list[str]):
        first = await self._updates.get()
        batch = [first]
        while len(batch) < self._batch_size:
            try:
                batch.append(self._updates.get_nowait())
            except asyncio.QueueEmpty:
                break
        return batch

    async def submit(self, update: Update) -> None:
        await self._updates.put(update)


@dataclass
class LoadStats:
    submitted: int = 0
    processed: int = 0
    errors: int = 0
    latencies_ms: list[float] = field(default_factory=list)


def _update(update_id: int, user_id: int, scenario: str) -> Update:
    user = User(id=user_id, is_bot=False, first_name="Load test")
    if scenario == "catalog":
        message = Message(
            message_id=update_id + 1,
            date=datetime.now(timezone.utc),
            chat=Chat(id=user_id, type="private"),
            from_user=user,
        )
        return Update(
            update_id=update_id,
            callback_query=CallbackQuery(
                id=f"load-{update_id}",
                from_user=user,
                chat_instance=f"load-chat-{user_id}",
                message=message,
                data="view_services",
            ),
        )
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id + 1,
            date=datetime.now(timezone.utc),
            chat=Chat(id=user_id, type="private"),
            from_user=user,
            text="synthetic gateway load test",
        ),
    )


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(math.ceil(percentile * len(ordered)) - 1, len(ordered) - 1)
    return round(ordered[max(index, 0)], 2)


async def run_load_test(
    *,
    bots: int = 100,
    rps: int = 100,
    duration: float = 20,
    batch_size: int = 100,
    max_inflight: int = 1000,
    scenario: str = "idle",
    api_url: str = "http://127.0.0.1:8000",
    api_key: str | None = None,
    api_keys: list[str] | None = None,
) -> dict:
    if bots < 1 or rps < 1 or duration <= 0 or batch_size < 1 or max_inflight < 1:
        raise ValueError("bots, rps, batch_size and max_inflight must be positive; duration must be > 0")
    if bots > 2000:
        raise ValueError("bots must be <= 2000")
    if scenario not in {"idle", "catalog"}:
        raise ValueError("scenario must be 'idle' or 'catalog'")
    if api_keys is not None and len(api_keys) != bots:
        raise ValueError("api_keys must contain exactly one key per synthetic bot")
    if scenario == "catalog" and not api_key and not api_keys:
        raise ValueError("catalog scenario requires LOAD_TEST_API_KEY (pass api_key programmatically)")
    if scenario == "catalog" and not api_url:
        raise ValueError("catalog scenario requires a backend API URL")

    target_updates = max(1, math.ceil(rps * duration))
    if target_updates > 1_000_000:
        raise ValueError("This runner is capped at 1,000,000 updates per run")
    if bot_manager.get_registered_tokens():
        raise RuntimeError("Run this benchmark in a fresh process with no registered bots")

    synthetic_bots: list[tuple[str, Bot, SyntheticPollingBot]] = []
    original_bots = bot_manager._bots
    original_route_update = gateway.route_update
    original_bot_call = Bot.__call__
    original_api_url = api_utils.API_URL
    original_client_api_request = client_handlers.api_request
    old_log_level = logger.logger.level
    aiogram_logger = logging.getLogger("aiogram.event")
    old_aiogram_level = aiogram_logger.level
    bot_manager._bots = {}
    stats = LoadStats()
    backend_requests = 0
    backend_errors = 0
    pending: dict[int, float] = {}
    capacity = asyncio.Semaphore(max_inflight)
    all_processed = asyncio.Event()
    poll_tasks: list[asyncio.Task] = []

    async def measured_route_update(bot_token: str, update: Update) -> None:
        try:
            await original_route_update(bot_token, update)
        except Exception:
            stats.errors += 1
            raise
        finally:
            queued_at = pending.pop(update.update_id, None)
            if queued_at is not None:
                stats.latencies_ms.append((time.perf_counter() - queued_at) * 1000)
                stats.processed += 1
                capacity.release()
                if stats.processed == target_updates:
                    all_processed.set()

    async def measured_api_request(*args, **kwargs):
        nonlocal backend_requests, backend_errors
        backend_requests += 1
        try:
            return await original_client_api_request(*args, **kwargs)
        except Exception:
            backend_errors += 1
            raise

    async def discard_telegram_method(self, method, request_timeout=None):
        return True

    try:
        if scenario == "catalog":
            api_utils.API_URL = api_url.rstrip("/")
            client_handlers.api_request = measured_api_request
            Bot.__call__ = discard_telegram_method

        for index in range(bots):
            token = f"{1_000_000_000 + index}:" + "L" * 35
            telegram_bot = Bot(token=token)
            polling_bot = SyntheticPollingBot(batch_size)
            bot_manager._bots[token] = BotInfo(
                bot_token=token,
                api_key=(api_keys[index] if api_keys else api_key)
                if scenario == "catalog"
                else "synthetic-load-test-key",
                owner_tg_id=9_000_000_000 + index,
                bot_tg_id=telegram_bot.id,
                bot=telegram_bot,
            )
            synthetic_bots.append((token, telegram_bot, polling_bot))

        gateway.route_update = measured_route_update
        logger.logger.setLevel(logging.ERROR)
        aiogram_logger.setLevel(logging.ERROR)
        poll_tasks = [
            asyncio.create_task(
                gateway.poll_bot_updates(
                    polling_bot,
                    bot_token=token,
                    bot_index=telegram_bot.id,
                )
            )
            for token, telegram_bot, polling_bot in synthetic_bots
        ]
        await asyncio.sleep(0)

        started = time.perf_counter()
        for update_id in range(target_updates):
            scheduled_at = started + update_id / rps
            delay = scheduled_at - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)

            await capacity.acquire()
            _, _, polling_bot = synthetic_bots[update_id % bots]
            pending[update_id] = time.perf_counter()
            await polling_bot.submit(
                _update(update_id, 8_000_000_000 + update_id, scenario)
            )
            stats.submitted += 1

        generation_finished = time.perf_counter()
        await asyncio.wait_for(all_processed.wait(), timeout=max(10, duration))
        finished = time.perf_counter()

        elapsed = finished - started
        return {
            "bots": bots,
            "scenario": scenario,
            "target_rps": rps,
            "target_updates": target_updates,
            "submitted": stats.submitted,
            "processed": stats.processed,
            "errors": stats.errors,
            "backend_requests": backend_requests,
            "backend_errors": backend_errors,
            "generation_seconds": round(generation_finished - started, 2),
            "elapsed_seconds": round(elapsed, 2),
            "achieved_updates_per_second": round(stats.processed / elapsed, 2),
            "latency_ms": {
                "p50": _percentile(stats.latencies_ms, 0.50),
                "p95": _percentile(stats.latencies_ms, 0.95),
                "p99": _percentile(stats.latencies_ms, 0.99),
            },
            "max_inflight": max_inflight,
            "note": (
                "Synthetic updates through polling and Dispatcher; Telegram API calls are stubbed."
                if scenario == "idle"
                else "Catalog scenario calls the configured AppointMe GET endpoint; Telegram API calls are stubbed."
            ),
        }
    finally:
        for task in poll_tasks:
            task.cancel()
        if poll_tasks:
            await asyncio.gather(*poll_tasks, return_exceptions=True)
        for _, telegram_bot, _ in synthetic_bots:
            await telegram_bot.session.close()
        gateway.route_update = original_route_update
        Bot.__call__ = original_bot_call
        api_utils.API_URL = original_api_url
        client_handlers.api_request = original_client_api_request
        bot_manager._bots = original_bots
        logger.logger.setLevel(old_log_level)
        aiogram_logger.setLevel(old_aiogram_level)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bots", type=int, default=100, help="simultaneous synthetic polling tasks (default: 100)")
    parser.add_argument("--rps", type=int, default=100, help="target update rate (default: 100)")
    parser.add_argument("--duration", type=float, default=20, help="traffic duration in seconds (default: 20)")
    parser.add_argument("--batch-size", type=int, default=100, help="updates returned per poll (default: 100)")
    parser.add_argument("--max-inflight", type=int, default=1000, help="maximum queued/processing updates (default: 1000)")
    parser.add_argument(
        "--scenario",
        choices=("idle", "catalog"),
        default="idle",
        help="idle dispatcher path or read-only catalog request (default: idle)",
    )
    parser.add_argument("--api-url", default="http://127.0.0.1:8000", help="AppointMe API base URL")
    parser.add_argument(
        "--api-key-env",
        default="LOAD_TEST_API_KEY",
        help="environment variable containing the test business API key (default: LOAD_TEST_API_KEY)",
    )
    parser.add_argument(
        "--api-keys-json-env",
        default="LOAD_TEST_API_KEYS_JSON",
        help="environment variable containing a JSON array with one test key per bot",
    )
    args = parser.parse_args()
    api_key = os.getenv(args.api_key_env)
    api_keys_json = os.getenv(args.api_keys_json_env)
    try:
        api_keys = json.loads(api_keys_json) if api_keys_json else None
    except json.JSONDecodeError:
        parser.error(f"{args.api_keys_json_env} must contain a JSON array; its value is never printed.")
    if api_keys is not None and (
        not isinstance(api_keys, list)
        or any(not isinstance(key, str) or not key for key in api_keys)
    ):
        parser.error(f"{args.api_keys_json_env} must contain a JSON array of non-empty strings.")
    if args.scenario == "catalog" and not api_key and not api_keys:
        parser.error(f"Set {args.api_key_env} in the process environment; its value is never printed.")

    result = asyncio.run(
        run_load_test(
            bots=args.bots,
            rps=args.rps,
            duration=args.duration,
            batch_size=args.batch_size,
            max_inflight=args.max_inflight,
            scenario=args.scenario,
            api_url=args.api_url,
            api_key=api_key,
            api_keys=api_keys,
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
