from aiogram.fsm.state import State, StatesGroup


class AdminStates(StatesGroup):
    # Управление сотрудниками
    add_staff_name = State()
    add_staff_role = State()
    add_staff_bio = State()
    add_staff_photo = State()
    update_staff_photo = State()
    delete_staff_confirm = State()
    edit_staff_field = State()
    staff_leave_start = State()
    staff_leave_end = State()
    
    # Управление услугами
    add_service_name = State()
    add_service_price = State()
    add_service_duration = State()
    add_service_description = State()
    add_service_photo = State()
    update_service_photo = State()
    delete_service_confirm = State()
    edit_service_field = State()
    
    # Привязка услуг к сотрудникам
    assign_services_select_staff = State()
    assign_services_select_services = State()
    
    # Управление графиком
    waiting_exception_date = State()
    waiting_custom_start = State()
    waiting_custom_end = State()
    update_business_name = State()
    update_business_bio = State()
    update_business_hours = State()
    update_business_break = State()
    update_business_weekends = State()
    update_business_reminders = State()
    broadcast_message = State()
    broadcast_confirm = State()
