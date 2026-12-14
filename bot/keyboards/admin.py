# Клавиатуры для админ-панели (тонкие обёртки над bot.ui)

from bot.config.config import bot_config
from bot.ui.core import keyboard, nav
from bot.ui.admin import panel, renew_markup


def get_admin_main_keyboard(stats: dict | None = None):
    """Главное меню админ-панели"""
    return panel(stats).markup


def get_admin_back_keyboard():
    """Кнопка назад в админ-панель"""
    return keyboard(nav(back="admin_back"))


def get_renew_subscription():
    """Кнопка продлить подписку (None, если контакт администратора не задан)"""
    return renew_markup(bot_config.admin_username)
