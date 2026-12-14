#!/usr/bin/env python3
"""Утилита для массовой установки webhook'ов для всех ботов Gateway.

Запуск:
  python setup_webhooks.py --url https://xxxx.ngrok.io
Или установите окружение `SETUP_NGROK_URL` и запустите без аргументов.
"""
import asyncio
import aiohttp
import os
import argparse
from bot.bot_manager import bot_manager
from bot.db.session import SessionFactory, dispose_engine
from bot.widgets.api import ALLOWED_UPDATES


async def set_webhooks(ngrok_url: str):
    if not ngrok_url:
        raise SystemExit("NGROK URL is required")

    async with SessionFactory() as db_session:
        await bot_manager.initialize(db_session)
        for token in bot_manager.get_registered_tokens():
            bot_info = bot_manager.get_bot_info(token)
            bot = await bot_manager.get_bot(token)
            webhook_url = f"{ngrok_url.rstrip('/')}/webhook/{bot_info.bot_tg_id}"
            try:
                await bot.set_webhook(
                    webhook_url,
                    allowed_updates=ALLOWED_UPDATES,
                )
                print(f"Bot {bot_info.bot_tg_id} -> {webhook_url}")
            except Exception as exc:
                print(f"Failed to set webhook for bot {bot_info.bot_tg_id}: {exc}")
    await bot_manager.close_all()
    await dispose_engine()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", help="Public URL (ngrok or domain) to set as webhook base")
    args = parser.parse_args()

    ngrok_url = args.url or os.getenv("SETUP_NGROK_URL") or os.getenv("NGROK_URL")
    if not ngrok_url:
        raise SystemExit("Provide --url or set SETUP_NGROK_URL/NGROK_URL env var")

    asyncio.run(set_webhooks(ngrok_url))


if __name__ == '__main__':
    main()
