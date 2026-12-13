# Клавиатуры для админ-панели

from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

from bot.config.config import bot_config


def get_admin_main_keyboard():
    """Главное меню админ-панели"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Записи", callback_data="admin_all_appointments")],
        [InlineKeyboardButton(text="➕ Создать запись", callback_data="admin_create_appointment")],
        [InlineKeyboardButton(text="👥 Управление сотрудниками", callback_data="admin_manage_staffs")],
        [InlineKeyboardButton(text="🛠️ Управление услугами", callback_data="admin_manage_services")],
        [InlineKeyboardButton(text="📅 Управление графиком", callback_data="admin_manage_schedule")],
        [InlineKeyboardButton(text="📊 Аналитика", callback_data="analytics:menu")],
        [InlineKeyboardButton(text="⭐ Подписка", callback_data="admin_subscription_info")]
    ])


def get_admin_back_keyboard():
    """Кнопка назад в админ-панель"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data="admin_back")]
    ])

def get_renew_subscription():
    """Кнопка продлить подписку """
    admin_username = bot_config.admin_username
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Продлить подписку", url=f"https://t.me/{admin_username}")]
    ])
