"""Экраны для клиентов бизнеса: меню, запись на услугу, мои записи."""

from __future__ import annotations

from datetime import date

from bot.utils.api import photo_reference

from .core import (
    Appt,
    ReplyKeyboardRemove,
    Screen,
    STATUS_DOT,
    STATUS_TEXT,
    b,
    block,
    business_bio_sections,
    btn,
    chunk,
    clock,
    danger,
    date_long,
    date_short,
    detail_lines,
    error_line,
    esc,
    failure_screen,
    flow_header,
    i,
    keyboard,
    local_now,
    mins,
    money,
    nav,
    noop,
    notice,
    phone_share_keyboard,
    plural,
    primary,
    success,
    title,
    when,
)

BOOK_TITLE = "Запись на услугу"
TOTAL_STEPS = 5

# ───────────────────────── Общее ──────────────────────────

def menu_keyboard():
    return keyboard(
        [primary("Записаться", "book_service")],
        [btn("Все услуги", "view_services")],
        [btn("Мои записи", "my_appointments")],
        [btn("О нас", "business_about")],
    )


def menu_only_keyboard(callback: str = "back_to_main"):
    return keyboard(nav(home=callback))


def summary(service=None, price=None, duration=None, staff=None,
            day: date | None = None, slot: str | None = None,
            today: date | None = None) -> str:
    """Компактная сводка выбранных деталей без вложенной цитаты."""
    lines = []
    if service:
        lines.append(f"Услуга: {b(service)}")
    if price is not None:
        lines.append(f"Стоимость: {b(money(price))}")
    if duration is not None:
        lines.append(f"Длительность: {esc(mins(duration))}")
    if staff:
        lines.append(f"Мастер: {esc(staff)}")
    if day:
        when_text = date_long(day, today)
        lines.append(f"Дата и время: {esc(f'{when_text} · {slot}' if slot else when_text)}")
    return "\n".join(lines)


# ───────────────────────── Главное меню ───────────────────

def home(
    first_name: str,
    upcoming: Appt | None = None,
    today: date | None = None,
    business_name: str | None = None,
) -> Screen:
    head = title(
        f"Добро пожаловать в {business_name}" if business_name else "Добро пожаловать",
        f"{first_name}, выберите услугу или посмотрите информацию о бизнесе.",
    )
    card = None
    if upcoming is not None:
        card = block(
            "Ближайшая запись",
            b(when(upcoming.start, None, today)),
            f"{esc(upcoming.service)}\nМастер: {esc(upcoming.staff)}",
        )
    return Screen(block(head, card), menu_keyboard())


def about_business(business_name: str | None, bio: dict | str | None) -> Screen:
    sections = business_bio_sections(bio)
    text = block(
        title("О нас", business_name or "Информация о бизнесе"),
        *(sections or ["Информация пока не добавлена."]),
    )
    return Screen(text, keyboard(nav(back="back_to_main")))


def service_unavailable() -> Screen:
    return Screen(notice("info", "Сервис временно недоступен", "Попробуйте обратиться чуть позже."))


# ───────────────────────── Шаг 1: услуга ──────────────────

def no_services() -> Screen:
    return Screen(
        notice("info", "Пока нет доступных услуг", "Загляните чуть позже."),
        menu_only_keyboard(),
    )


def services_list(services: list[dict]) -> Screen:
    rows = [
        [btn(
            f"{s['name']}  ·  {money(s['price'])}"
            + (" (неактивно)" if s.get("is_active") is False else ""),
            f"catalog_service:{s['id']}",
        )]
        for s in services
    ]
    text = block(
        title("Услуги"),
        "Стоимость и длительность указаны в описании каждой услуги.",
        "Выберите услугу, чтобы посмотреть подробности и мастеров.",
    )
    return Screen(text, keyboard(*rows, nav(back="back_to_main")))


def service_detail(service: dict, staffs: list[dict], *, back: str = "view_services") -> Screen:
    description = (service.get("description") or "").strip()
    available = service.get("is_active") is not False
    facts = [
        f"Стоимость: {b(money(service.get('price')))}",
        f"Длительность: {esc(mins(service.get('duration_minutes')))}",
    ]
    text = block(
        title(service.get("name") or "Услуга"),
        "\n".join(facts),
        f"<b>Об услуге</b>\n{esc(description)}" if description else None,
        "Ниже представлены мастера, которые оказывают эту услугу."
        if available else "Сейчас эта услуга недоступна для записи.",
    )
    rows = [
        [btn(
            f"{staff.get('name', 'Мастер')} — {staff.get('role') or 'без роли'}",
            f"preview_staff:{service['id']}:{staff['id']}",
        )]
        for staff in staffs
    ]
    if staffs and available:
        rows.append([success("Записаться на услугу", f"choose_booking_staff:{service['id']}")])
    elif available:
        text = block(text, "Пока нет мастеров, доступных для этой услуги.")
    rows.append(nav(back=back))
    return Screen(text, keyboard(*rows), photo_url=photo_reference(service))


def booking_staff_list(service: dict, staffs: list[dict]) -> Screen:
    rows = [
        [btn(
            f"{staff.get('name', 'Мастер')} — {staff.get('role') or 'без роли'}",
            f"staff_{staff['id']}",
        )]
        for staff in staffs
    ]
    rows.append(nav(back=f"catalog_service:{service['id']}"))
    return Screen(
        block(
            title("Выберите мастера"),
            f"Услуга: {b(service.get('name') or '')}",
            "Откройте карточку мастера, чтобы посмотреть его описание.",
        ),
        keyboard(*rows),
    )


def staff_detail(service: dict, staff: dict, *, back: str) -> Screen:
    bio = (staff.get("bio") or "").strip()
    text = block(
        title(staff.get("name") or "Мастер"),
        f"Специализация: {esc(staff.get('role') or 'не указана')}",
        f"<b>О мастере</b>\n{esc(bio)}" if bio else None,
        f"Услуга: {b(service.get('name') or '')}",
    )
    return Screen(
        text,
        keyboard(
            [success("Записаться к мастеру", f"book_staff:{service['id']}:{staff['id']}")],
            nav(back=back),
        ),
        photo_url=photo_reference(staff),
    )


def service_gone() -> Screen:
    return failure_screen("Эта услуга больше недоступна", menu_only_keyboard())


# ───────────────────────── Шаг 2: мастер ──────────────────

def no_staff() -> Screen:
    return Screen(
        notice("info", "Пока нет мастеров для этой услуги", "Попробуйте выбрать другую услугу."),
        keyboard([primary("Выбрать другую услугу", "book_service")], nav(home="back_to_main")),
    )


def staffs_list(staffs: list[dict], *, service, price, duration) -> Screen:
    rows = [[btn(f"{s['name']} · {s['role']}", f"staff_{s['id']}")] for s in staffs]
    text = block(
        flow_header(BOOK_TITLE, 2, TOTAL_STEPS),
        summary(service=service, price=price, duration=duration),
        "Выберите мастера",
    )
    return Screen(text, keyboard(*rows, nav(back="book_service", cancel="cancel")))


# ───────────────────────── Шаг 3: день ────────────────────

CALENDAR_HINT = "Выделены дни со свободным временем, точкой — без свободных мест."


def calendar_screen(markup, *, service, price, duration, staff, today: date | None = None) -> Screen:
    text = block(
        flow_header(BOOK_TITLE, 3, TOTAL_STEPS),
        summary(service=service, price=price, duration=duration, staff=staff),
        "Выберите день",
        i(CALENDAR_HINT),
    )
    return Screen(text, markup)


def no_free_days() -> Screen:
    return Screen(
        notice("info", "Нет свободных слотов",
               "У этого мастера нет свободного времени на ближайший месяц. Попробуйте выбрать другого мастера."),
        keyboard([primary("Выбрать другого мастера", "back_to_staff")], nav(home="back_to_main")),
    )


# ───────────────────────── Шаг 4: время ───────────────────

def _part_of_day(hhmm: str) -> str:
    try:
        hour = int(hhmm[:2])
    except ValueError:
        return "День"
    if hour < 12:
        return "Утро"
    if hour < 17:
        return "День"
    return "Вечер"


_PART_LABEL = {
    "Утро": "Утро · до 12:00",
    "День": "День · 12:00–17:00",
    "Вечер": "Вечер · после 17:00",
}


def slots_markup(times: list[str], *, back: str = "cancel_timesheet", cancel: str = "cancel",
                 back_label: str = "‹ К датам", item_data=lambda idx: f"time_slot_{idx}"):
    """Сетка времени, сгруппированная по частям дня. Индексы callback — сквозные."""
    groups: dict[str, list] = {"Утро": [], "День": [], "Вечер": []}
    for idx, t in enumerate(times):
        groups[_part_of_day(t)].append(btn(t, item_data(idx)))
    filled = [name for name, items in groups.items() if items]

    rows = []
    for name in filled:
        if len(filled) > 1:
            rows.append([noop(_PART_LABEL[name])])
        rows.extend(chunk(groups[name], 4))
    rows.append(nav(back=back, cancel=cancel, back_label=back_label))
    return keyboard(*rows)


def slots_screen(times: list[str], *, service, price, duration, staff, day: date,
                 today: date | None = None) -> Screen:
    n = len(times)
    text = block(
        flow_header(BOOK_TITLE, 4, TOTAL_STEPS),
        summary(service=service, price=price, duration=duration, staff=staff, day=day, today=today),
        "Выберите время",
        i(f"Свободно: {n} {plural(n, ('окно', 'окна', 'окон'))}"),
    )
    return Screen(text, slots_markup(times))


def no_slots_for_day() -> Screen:
    return Screen(
        notice("info", "На эту дату нет свободных мест", "Попробуйте выбрать другой день."),
        keyboard([primary("‹ К датам", "cancel_timesheet")], nav(home="back_to_main")),
    )


# ───────────────────────── Шаг 5: контакты ────────────────

def ask_name(*, first_name: str | None, service, price, duration, staff, day: date, slot: str,
             today: date | None = None, error: str | None = None) -> Screen:
    text = block(
        flow_header(BOOK_TITLE, 5, TOTAL_STEPS),
        summary(service=service, price=price, duration=duration, staff=staff,
                day=day, slot=slot, today=today),
        "Как вас записать?",
        i("Напишите имя в чат — или нажмите кнопку ниже."),
        error_line(error),
    )
    rows = []
    if first_name:
        short = first_name if len(first_name) <= 24 else first_name[:23] + "…"
        rows.append([primary(f"Записать на «{short}»", "use_tg_name")])
    rows.append(nav(back="back_to_times", cancel="cancel"))
    return Screen(text, keyboard(*rows))


def ask_phone(*, name: str, service, price, duration, staff, day: date, slot: str,
              today: date | None = None, error: str | None = None) -> Screen:
    text = block(
        flow_header(BOOK_TITLE, 5, TOTAL_STEPS),
        summary(service=service, price=price, duration=duration, staff=staff,
                day=day, slot=slot, today=today),
        f"{b(name)}, остался номер телефона для связи.",
        i("Поделитесь номером кнопкой ниже или введите его вручную, например +79991234567."),
        error_line(error),
    )
    return Screen(text, reply_keyboard=phone_share_keyboard())


def booking_cancelled() -> Screen:
    return Screen(
        notice("info", "Запись отменена"),
        menu_keyboard(),
        reply_keyboard=ReplyKeyboardRemove(),
    )


def booked(*, service, price, staff, start, end, today: date | None = None) -> Screen:
    text = block(
        notice("success", "Вы записаны"),
        detail_lines(
            f"Услуга: {b(service)}",
            f"Дата: {esc(date_long(start.date(), today))}",
            f"Время: {clock(start)}–{clock(end)}",
            f"Стоимость: {b(money(price))}",
            f"Мастер: {esc(staff)}",
        ),
        "Ждём вас! Если планы изменятся — отменить запись можно в разделе «Мои записи».",
    )
    return Screen(text, keyboard([primary("Мои записи", "my_appointments")], nav(home="back_to_main")))


def appointment_limit() -> Screen:
    return Screen(
        notice("warning", "Достигнут лимит активных записей",
               "Дождитесь завершения текущей записи или отмените одну из них в разделе «Мои записи»."),
        keyboard([primary("Мои записи", "my_appointments")], nav(home="back_to_main")),
    )


# ───────────────────────── Мои записи ─────────────────────

def no_appointments() -> Screen:
    return Screen(
        block(title("У вас пока нет записей", "Когда запишетесь на услугу, она появится здесь.")),
        keyboard([primary("Записаться", "book_service")], nav(home="back_to_main")),
    )


def my_appointments(appts: list[Appt], today: date | None = None) -> Screen:
    n = len(appts)
    upcoming = [
        appointment
        for appointment in appts
        if appointment.status == "scheduled" and appointment.start > local_now()
    ]
    nearest = min(upcoming, key=lambda appointment: appointment.start, default=None)
    parts = [
        title("Ваши записи"),
        f"Всего: {n} {plural(n, ('запись', 'записи', 'записей'))}.",
    ]
    if nearest is not None:
        parts.append(block(
            "<b>Ближайшая запись</b>",
            f"{esc(nearest.service)} · {esc(nearest.staff)}",
            esc(when(nearest.start, nearest.end, today)),
        ))
    elif n:
        parts.append("Предстоящих записей нет.")
    parts.append("Нажмите на запись, чтобы посмотреть детали.")

    rows = [
        [btn(
            _appointment_button_label(appointment),
            f"view_appointment_{appointment.id}",
        )]
        for appointment in appts
    ]
    rows.append(nav(home="back_to_main"))
    return Screen(block(*parts), keyboard(*rows))


def _appointment_button_label(appointment: Appt) -> str:
    label = (
        f"{appointment.service} • {appointment.staff} • "
        f"{appointment.start:%d.%m.%Y}"
    )
    return label if len(label) <= 64 else f"{label[:61].rstrip()}..."


def appointment_detail(appointment: Appt, today: date | None = None) -> Screen:
    status_dot = STATUS_DOT.get(appointment.status, "")
    status_text = STATUS_TEXT.get(appointment.status, appointment.status)
    text = block(
        title("Запись", f"{status_dot} {status_text}".strip()),
        detail_lines(
            f"Услуга: {esc(appointment.service)}",
            f"Мастер: {esc(appointment.staff)}",
            f"Дата и время: {esc(when(appointment.start, appointment.end, today))}",
            f"Стоимость: {b(money(appointment.price))}",
        ),
    )
    rows = []
    if appointment.status == "scheduled" and appointment.start > local_now():
        rows.append([
            primary("Перенести запись", f"reschedule_appointment_{appointment.id}"),
            danger("Отменить запись", f"cancel_appointment_{appointment.id}"),
        ])
    else:
        text = block(text, "Для этой записи действия недоступны.")
    rows.append(nav(back="my_appointments"))
    return Screen(text, keyboard(*rows))


def appointment_not_found() -> Screen:
    return Screen(
        notice("warning", "Запись не найдена", "Обновите список записей и попробуйте ещё раз."),
        keyboard([primary("Мои записи", "my_appointments")], nav(home="back_to_main")),
    )


def appointment_rescheduled() -> Screen:
    return Screen(
        notice("success", "Запись перенесена", "Новое время сохранено."),
        keyboard([primary("Мои записи", "my_appointments")], nav(home="back_to_main")),
    )


def confirm_cancel(appointment_id) -> Screen:
    text = title(
        "Отменить запись?",
        "Это действие нельзя будет вернуть. Если передумаете — придётся записываться заново.",
    )
    return Screen(text, keyboard(
        [danger("Да, отменить запись", f"confirm_cancel_{appointment_id}")],
        [btn("Не отменять", f"view_appointment_{appointment_id}")],
    ))


def cancelled() -> Screen:
    return Screen(
        notice("success", "Запись отменена", "Будем рады видеть вас снова!"),
        menu_keyboard(),
    )
