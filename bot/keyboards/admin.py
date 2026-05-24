# Клавиатуры для админ-панели

from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton


def get_admin_main_keyboard():
    """Главное меню админ-панели"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Записи", callback_data="admin_all_appointments")],
        [InlineKeyboardButton(text="➕ Создать запись", callback_data="admin_create_appointment")],
        [InlineKeyboardButton(text="👥 Управление сотрудниками", callback_data="admin_manage_staffs")],
        [InlineKeyboardButton(text="🛠️ Управление услугами", callback_data="admin_manage_services")],
        [InlineKeyboardButton(text="📅 Управление графиком", callback_data="admin_manage_schedule")]
    ])


def get_admin_back_keyboard():
    """Кнопка назад в админ-панель"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
    ])
