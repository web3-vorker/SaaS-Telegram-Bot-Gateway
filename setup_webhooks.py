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
from bot.config.gateway_config import gateway_config


async def set_webhooks(ngrok_url: str):
    if not ngrok_url:
        raise SystemExit("NGROK URL is required")

    async with aiohttp.ClientSession() as session:
        for token in list(gateway_config.bot_token_map.keys()):
            # Формируем URL по формату /tg/{TOKEN}
            webhook_url = f"{ngrok_url.rstrip('/')}/tg/{token}"
            api_url = f"https://api.telegram.org/bot{token}/setWebhook"
            payload = {"url": webhook_url}
            try:
                async with session.post(api_url, json=payload, timeout=30) as resp:
                    data = await resp.json()
                    print(f"Token {token[:20]}... -> {data}")
            except Exception as e:
                print(f"Failed to set webhook for {token[:20]}: {e}")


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
