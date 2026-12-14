from __future__ import annotations

from io import BytesIO
from pathlib import PurePosixPath

from aiogram.types import Message

MAX_PHOTO_SIZE = 5 * 1024 * 1024
_PHOTO_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


async def download_telegram_photo(message: Message) -> tuple[bytes, str, str]:
    if not message.photo:
        raise ValueError("Пришлите фотографию как фото, а не как файл.")

    photo = message.photo[-1]
    if photo.file_size is not None and photo.file_size > MAX_PHOTO_SIZE:
        raise ValueError("Размер фотографии не должен превышать 5 МиБ.")

    if message.bot is None:
        raise RuntimeError("Не удалось определить Telegram-бота для загрузки фотографии.")

    telegram_file = await message.bot.get_file(photo.file_id)
    if not telegram_file.file_path:
        raise RuntimeError("Telegram не вернул путь к фотографии.")

    extension = PurePosixPath(telegram_file.file_path).suffix.lower()
    content_type = _PHOTO_CONTENT_TYPES.get(extension)
    if content_type is None:
        raise ValueError("Поддерживаются фотографии JPG, PNG и WebP.")

    buffer = BytesIO()
    await message.bot.download_file(telegram_file.file_path, destination=buffer)
    content = buffer.getvalue()
    if not content:
        raise ValueError("Не удалось скачать фотографию из Telegram.")
    if len(content) > MAX_PHOTO_SIZE:
        raise ValueError("Размер фотографии не должен превышать 5 МиБ.")

    return content, f"photo{extension}", content_type
