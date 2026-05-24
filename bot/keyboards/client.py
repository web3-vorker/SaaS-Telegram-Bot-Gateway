# Клавиатуры для клиентов

from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def get_client_main_menu():
    """Главное меню для клиента"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Записаться на услугу", callback_data="book_service")],
        [InlineKeyboardButton(text="📋 Мои записи", callback_data="my_appointments")],
    ])


def get_cancel_keyboard():
    """Кнопка отмены"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отменить", callback_data="cancel")]
    ])


def get_back_to_menu_keyboard():
    """Кнопка возврата в главное меню"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Главное меню", callback_data="back_to_main")]
    ])