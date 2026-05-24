from aiogram.fsm.storage.memory import MemoryStorage
from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from dotenv import load_dotenv
import os

load_dotenv()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

storage = MemoryStorage()
dp = Dispatcher(storage=storage)


async def create_bot() -> Bot:
    """Создает экземпляр бота"""
    return Bot(token=BOT_TOKEN)
