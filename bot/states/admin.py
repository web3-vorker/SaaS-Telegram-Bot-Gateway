from aiogram.fsm.state import State, StatesGroup


class AdminStates(StatesGroup):
    # Управление сотрудниками
    add_staff_name = State()
    add_staff_role = State()
    delete_staff_confirm = State()
    
    # Управление услугами
    add_service_name = State()
    add_service_price = State()
    add_service_duration = State()
    add_service_description = State()
    delete_service_confirm = State()
    
    # Привязка услуг к сотрудникам
    assign_services_select_staff = State()
    assign_services_select_services = State()
    
    # Управление графиком
    waiting_exception_date = State()
    waiting_custom_start = State()
    waiting_custom_end = State()
