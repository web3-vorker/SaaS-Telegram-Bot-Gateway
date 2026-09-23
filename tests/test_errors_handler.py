import pytest
from types import SimpleNamespace

from bot.handlers.errors import register_error_handlers


class FakeDispatcher:
    def __init__(self):
        self.handler = None

        class ErrorObserver:
            def __init__(self, owner):
                self.owner = owner

            def register(self, func):
                self.owner.handler = func
                return func

        self.errors = ErrorObserver(self)


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text):
        self.sent.append({"chat_id": chat_id, "text": text})


class FakeChat:
    def __init__(self, chat_id):
        self.id = chat_id


class FakeUser:
    def __init__(self, user_id):
        self.id = user_id


class FakeUpdate:
    def __init__(self, chat_id=None, callback_query=None):
        self.update_id = 42
        self.message = None
        self.callback_query = callback_query
        self.effective_chat = FakeChat(chat_id) if chat_id is not None else None


@pytest.mark.asyncio
async def test_error_handler_falls_back_to_effective_chat():
    dp = FakeDispatcher()
    register_error_handlers(dp)
    bot = FakeBot()
    update = FakeUpdate(chat_id=12345)
    event = SimpleNamespace(update=update, exception=RuntimeError("boom"))

    handled = await dp.handler(event, bot)

    assert handled is True
    assert bot.sent == [{"chat_id": 12345, "text": "Произошла ошибка. Попробуйте ещё раз."}]


@pytest.mark.asyncio
async def test_error_handler_falls_back_to_callback_user():
    dp = FakeDispatcher()
    register_error_handlers(dp)
    bot = FakeBot()
    callback_query = SimpleNamespace(message=None, from_user=FakeUser(54321))
    update = FakeUpdate(callback_query=callback_query)
    event = SimpleNamespace(update=update, exception=RuntimeError("boom"))

    handled = await dp.handler(event, bot)

    assert handled is True
    assert bot.sent == [{"chat_id": 54321, "text": "Произошла ошибка. Попробуйте ещё раз."}]
