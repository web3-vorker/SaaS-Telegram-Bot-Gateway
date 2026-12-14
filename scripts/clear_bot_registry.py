import argparse
import asyncio

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from bot.db.models.telegram_bot import TelegramBot
from bot.db.session import SessionFactory, dispose_engine


async def clear_bot_registry(
    *,
    execute: bool,
    confirmed: bool,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> int:
    if execute and not confirmed:
        raise ValueError("Deletion requires the explicit confirmation flag")

    factory = session_factory or SessionFactory
    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(TelegramBot))
        count = count or 0

        if execute:
            await session.execute(delete(TelegramBot))
            await session.commit()

        return count


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Preview or delete all registered bot records from the Gateway database. "
            "Stop the Gateway process before deleting records."
        )
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Delete all bot records. Without this flag, only a dry run is performed.",
    )
    parser.add_argument(
        "--confirm-delete-all",
        action="store_true",
        help="Required together with --execute to authorize deleting every bot record.",
    )
    return parser.parse_args()


async def main() -> int:
    args = parse_args()
    if args.execute and not args.confirm_delete_all:
        print("Refusing to delete records: pass --confirm-delete-all with --execute.")
        return 2

    try:
        count = await clear_bot_registry(
            execute=args.execute,
            confirmed=args.confirm_delete_all,
        )
        if args.execute:
            print(f"Deleted {count} bot record(s) from the Gateway database.")
        else:
            print(
                f"Dry run: {count} bot record(s) would be deleted. "
                "No data was changed. Stop the Gateway, then rerun with "
                "--execute --confirm-delete-all to delete them."
            )
        return 0
    finally:
        await dispose_engine()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
