# Утилиты для работы с timezone в боте

from datetime import datetime, timedelta

# TODO: получать из конфига или API
TIMEZONE_OFFSET = 3  # UTC+3


def utc_to_local(dt: datetime) -> datetime:
    """
    Конвертирует UTC datetime в локальное время.
    
    Args:
        dt: datetime в UTC (naive или aware)
    
    Returns:
        datetime в локальном времени (naive)
    """
    if dt is None:
        return None
    
    # Убираем timezone info если есть
    if dt.tzinfo is not None:
        dt = dt.replace(tzinfo=None)
    
    # Добавляем offset
    return dt + timedelta(hours=TIMEZONE_OFFSET)


def format_time(dt: datetime) -> str:
    """
    Форматирует datetime в строку времени HH:MM в локальном времени.
    
    Args:
        dt: datetime в UTC
    
    Returns:
        Строка формата "HH:MM" в локальном времени
    """
    local_dt = utc_to_local(dt)
    return local_dt.strftime('%H:%M')


def format_datetime(dt: datetime) -> str:
    """
    Форматирует datetime в строку даты и времени в локальном времени.
    
    Args:
        dt: datetime в UTC
    
    Returns:
        Строка формата "DD.MM.YYYY HH:MM" в локальном времени
    """
    local_dt = utc_to_local(dt)
    return local_dt.strftime('%d.%m.%Y %H:%M')
