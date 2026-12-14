from aiogram.fsm.state import State, StatesGroup


class AdminBookingStates(StatesGroup):
    """
    Состояния для создания записи администратором.
    Намеренно отделены от BookingStates (клиентский флоу записи),
    чтобы callback_data и состояния не пересекались между
    клиентскими и админскими хендлерами.
    """
    choosing_service = State()
    choosing_staff = State()
    choosing_date = State()
    choosing_time = State()
    entering_name = State()
    entering_phone = State()