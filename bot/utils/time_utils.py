# Утилиты для работы с datetime - единый подход (naive UTC везде)

from datetime import datetime, timedelta, timezone

from bot.config.config import bot_config
from bot.utils.context import current_timezone_offset


def now_utc() -> datetime:
    """
    Возвращает текущее время в UTC без timezone (naive).
    Используется везде в проекте для консистентности.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)

def to_local_time(utc_dt: datetime, offset_hours: int) -> datetime:
    """
    Преобразует naive UTC datetime в локальное время с учетом смещения.
    """
    return utc_dt + timedelta(hours=offset_hours)


def utc_to_local(utc_dt: datetime) -> datetime:
    """Convert UTC datetime using the configured Gateway offset."""
    if utc_dt is None:
        return None
    if utc_dt.tzinfo is not None:
        utc_dt = utc_dt.replace(tzinfo=None)
    offset = current_timezone_offset.get()
    return to_local_time(utc_dt, bot_config.utc_offset_hours if offset is None else offset)


def format_time(utc_dt: datetime) -> str:
    return utc_to_local(utc_dt).strftime("%H:%M")


def format_datetime(utc_dt: datetime) -> str:
    return utc_to_local(utc_dt).strftime("%d.%m.%Y %H:%M")

def format_time_for_display(utc_time_str: str, offset_hours: int) -> str:
    """
    Преобразует строку времени в формате "HH:MM - HH:MM" из UTC в локальное время и возвращает строку для отображения.
    """

    try:
        start_time_str, end_time_str = utc_time_str.split(" - ")
        start_time_utc = datetime.strptime(start_time_str, "%H:%M")
        end_time_utc = datetime.strptime(end_time_str, "%H:%M")
        
        start_time_local = to_local_time(start_time_utc, offset_hours)
        end_time_local = to_local_time(end_time_utc, offset_hours)
        
        return f"{start_time_local.strftime('%H:%M')} - {end_time_local.strftime('%H:%M')}"
    except Exception as e:
        # Если формат времени не соответствует ожиданиям, возвращаем исходную строку
        print(f"Ошибка при форматировании времени: {e}")
        return utc_time_str