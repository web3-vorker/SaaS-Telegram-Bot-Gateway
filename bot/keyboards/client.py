# Клавиатуры для клиентов (тонкие обёртки над bot.ui — единый стиль в одном месте)

from bot.ui.core import keyboard, nav
from bot.ui.client import menu_keyboard


def get_client_main_menu():
    """Главное меню для клиента"""
    return menu_keyboard()


def get_cancel_keyboard():
    """Кнопка отмены"""
    return keyboard(nav(cancel="cancel"))


def get_back_to_menu_keyboard():
    """Кнопка возврата в главное меню"""
    return keyboard(nav(home="back_to_main"))
