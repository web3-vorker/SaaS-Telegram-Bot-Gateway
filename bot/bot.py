"""Compatibility entrypoint for the database-backed multi-bot Gateway."""

import asyncio

from bot.gateway import main


if __name__ == "__main__":
    asyncio.run(main())
