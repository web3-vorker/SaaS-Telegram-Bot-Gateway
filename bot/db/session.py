import asyncio
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from bot.config.gateway_config import gateway_config
from bot.db.models.telegram_bot import TelegramBot


DATABASE_URL = gateway_config.database_url
engine: AsyncEngine = create_async_engine(DATABASE_URL, echo=False, pool_pre_ping=True)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
  async with SessionFactory() as session:
    yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def dispose_engine() -> None:
  await engine.dispose()


# async def main():
#   async with SessionFactory() as session:
#     result = await session.execute(select(TelegramBot))
#     bots = result.scalars().all()
#     if bots:
#       for bot in bots:
#         await session.delete(bot)

#     result_after_delete = await session.execute(select(TelegramBot))
#     bots_after_delete = result_after_delete.scalars().all()
#     print(bots_after_delete)

#     await session.commit()


# asyncio.run(main())