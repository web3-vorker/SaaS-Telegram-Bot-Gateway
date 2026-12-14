"""Экраны админ-панели владельца бизнеса."""

from __future__ import annotations

from datetime import date, datetime

from bot.utils.api import photo_reference

from .client import slots_markup
from .client import summary as _summary
from .core import (
    MONTHS_GEN,
    STATUS_DOT,
    STATUS_TEXT,
    WEEKDAYS_FULL,
    WEEKDAYS_SHORT,
    Appt,
    Screen,
    b,
    block,
    btn,
    business_bio_sections,
    chunk,
    clock,
    danger,
    date_long,
    date_short,
    day_label,
    detail_lines,
    error_line,
    esc,
    flow_header,
    i,
    keyboard,
    mins,
    money,
    mono,
    nav,
    notice,
    pager,
    plural,
    primary,
    success,
    tg_username_link,
    title,
)

BOOK_TITLE = "Новая запись"
BOOK_STEPS = 5  # услуга · мастер · дата · время · клиент

_APT = ("запись", "записи", "записей")


def _count(n: int, forms=_APT) -> str:
    return f"{n} {plural(n, forms)}"


# ───────────────────────── Главная панель ─────────────────

def renew_markup(admin_username: str | None):
    """Кнопка «Продлить подписку» (None, если не задан контакт администратора)."""
    if not admin_username:
        return None
    username = str(admin_username).lstrip("@")
    return keyboard([primary("Продлить подписку", url=f"https://t.me/{username}")])


def panel(stats: dict | None = None, today: date | None = None) -> Screen:
    """Главная панель. ``stats`` — сводка дня (или None, если не удалось загрузить).

    stats: {"today": int, "tomorrow": int, "unmarked": int, "next": Appt | None}
    """
    head = title("Панель управления", date_long(today) if today else None)

    card = None
    if stats:
        lines = [
            f"Сегодня — {b(_count(stats['today']))}",
            f"Завтра — {b(_count(stats['tomorrow']))}",
        ]
        if stats.get("unmarked"):
            lines.append(f"Без отметки — {b(stats['unmarked'])}")
        nxt: Appt | None = stats.get("next")
        if nxt is not None:
            lines.append(f"Следующая запись: {b(clock(nxt.start))}")
            lines.append(f"Клиент: {esc(nxt.client)} · услуга: {esc(nxt.service)}")
        card = detail_lines(*lines)

    foot = i("О новых и отменённых записях бот пришлёт уведомление сам.")
    body = None if card else "Записи, сотрудники, услуги и график — всё под рукой."

    today_n = stats["today"] if stats else None
    unmarked = stats.get("unmarked", 0) if stats else 0

    rows = [
        [
            primary("Записи" + (f" · {today_n}" if today_n else ""), "admin_all_appointments"),
            success("Новая запись", "admin_create_appointment"),
        ],
    ]
    if unmarked:
        rows.append([danger(f"Отметить визиты · {unmarked}", "apt_filter:unmarked")])
    rows += [
        [btn("Аналитика", "admin_analytics")],
        [btn("Сотрудники", "admin_manage_staffs"), btn("Услуги", "admin_manage_services")],
        [btn("Рассылка клиентам", "admin_broadcast_start")],
        [btn("График", "admin_manage_schedule"), btn("Настройки", "admin_settings")],
        [btn("Подписка", "admin_subscription_info")],
    ]
    return Screen(block(head, card, body, foot), keyboard(*rows))


def analytics_menu(period_days: int = 30) -> Screen:
    period_buttons = [
        btn(f"{'✓ ' if days == period_days else ''}{days} дней", f"analytics_period:{days}")
        for days in (7, 30, 90)
    ]
    return Screen(
        block(
            title("Аналитика"),
            f"Период: последние {period_days} дней.",
            "Выберите показатели или выгрузите записи в CSV.",
        ),
        keyboard(
            period_buttons,
            [primary("Записи", "analytics_appointments"), btn("Загрузка мастеров", "analytics_staff_load")],
            [btn("Выручка", "analytics_revenue"), btn("Популярность услуг", "analytics_services")],
            [btn("Клиенты", "analytics_clients")],
            [success("Экспорт записей", "analytics_export")],
            nav(back="admin_back"),
        ),
    )


def _analytics_period_text(period: dict, period_days: int) -> str:
    start = date.fromisoformat(period["from_date"])
    end = date.fromisoformat(period["to_date"])
    return f"За {period_days} дней · {date_short(start)}–{date_short(end)}"


def _analytics_back(
    page: int | None = None,
    total_pages: int | None = None,
    callback: str | None = None,
):
    rows = []
    if page is not None and total_pages is not None and callback is not None:
        rows.append(pager(page, total_pages, lambda next_page: f"{callback}:{next_page}"))
    rows.append([btn("К аналитике", "admin_analytics")])
    rows.append(nav(back="admin_back"))
    return keyboard(*rows)


def analytics_appointments(
    data: dict,
    appointments: list[Appt],
    *,
    period_days: int,
    page: int,
) -> Screen:
    counts = data.get("status_counts", {})
    summary = [
        f"{STATUS_TEXT.get(status, status)}: {b(count)}"
        for status, count in counts.items()
    ]
    summary.insert(0, f"Всего: {b(data.get('total', 0))}")

    popular_times = data.get("popular_times", [])
    if popular_times:
        times = [
            f"{WEEKDAYS_FULL[item['weekday']]} · {item['hour']:02d}:00 — {item['appointments']}"
            for item in popular_times
            if 0 <= item.get("weekday", -1) < len(WEEKDAYS_FULL)
            and 0 <= item.get("hour", -1) <= 23
        ]
        if times:
            summary.extend(["Популярное время:", *times])

    cards = []
    for appointment in appointments:
        stamp = f"{date_short(appointment.start.date())} {clock(appointment.start)}"
        cards.append(
            detail_lines(
                f"{STATUS_DOT.get(appointment.status, '⚪')} {b(stamp)} · {esc(appointment.client)}",
                f"{esc(appointment.service)} · {esc(appointment.staff)} · {b(money(appointment.price))}",
            )
        )

    page_count = max((data.get("total", 0) + data.get("limit", 1) - 1) // data.get("limit", 1), 1)
    text = block(
        title("Аналитика · Записи", _analytics_period_text(data["period"], period_days)),
        detail_lines(*summary),
        block(*cards) if cards else "Записей за этот период нет.",
    )
    return Screen(
        text,
        _analytics_back(
            page=page,
            total_pages=page_count,
            callback="analytics_appointments_page",
        ) if page_count > 1 else _analytics_back(),
    )


def analytics_staff_load(data: dict, *, period_days: int) -> Screen:
    lines = []
    for item in data.get("items", []):
        lines.append(
            detail_lines(
                b(item["name"]),
                f"Записей: {item['appointments']}",
                f"Занято: {mins(item['busy_minutes'])}",
            )
        )
    return Screen(
        block(
            title("Аналитика · Загрузка мастеров", _analytics_period_text(data["period"], period_days)),
            block(*lines) if lines else "За этот период записей не было.",
        ),
        _analytics_back(),
    )


def analytics_revenue(data: dict, *, period_days: int) -> Screen:
    staff_lines = [
        f"{esc(item['name'])} — {b(money(item['revenue']))} · {item['appointments']} виз."
        for item in data.get("by_staff", [])
    ]
    service_lines = [
        f"{esc(item['name'])} — {b(money(item['revenue']))} · {item['appointments']} виз."
        for item in data.get("by_service", [])
    ]
    return Screen(
        block(
            title("Аналитика · Выручка", _analytics_period_text(data["period"], period_days)),
            f"Получено: {b(money(data['revenue']))}",
            f"Завершённых визитов: {b(data['appointments'])}",
            "<b>По мастерам</b>",
            detail_lines(*staff_lines) if staff_lines else "Завершённых визитов нет.",
            "<b>По услугам</b>",
            detail_lines(*service_lines) if service_lines else "Завершённых визитов нет.",
        ),
        _analytics_back(),
    )


def analytics_services(data: dict, *, period_days: int) -> Screen:
    lines = [
        detail_lines(
            b(item["name"]),
            f"Записей: {item['appointments']} · завершено: {item['completed_appointments']}",
            f"Выручка: {b(money(item['revenue']))}",
        )
        for item in data.get("items", [])
    ]
    return Screen(
        block(
            title("Аналитика · Популярность услуг", _analytics_period_text(data["period"], period_days)),
            block(*lines) if lines else "Услуг пока нет.",
        ),
        _analytics_back(),
    )


def analytics_clients(data: dict, *, period_days: int, page: int) -> Screen:
    summary = detail_lines(
        f"Всего клиентов: {b(data['total_clients'])}",
        f"Новых за период: {b(data['new_clients'])}",
        f"С визитами за период: {b(data['active_clients'])}",
        f"Повторных клиентов: {b(data['returning_clients'])} · {data['repeat_rate_percent']}%",
    )
    cards = []
    for item in data.get("items", []):
        created_at = item.get("created_at")
        created_date = date.fromisoformat(created_at[:10]) if created_at else None
        last_visit = item.get("last_visit")
        last_visit_date = datetime.fromisoformat(last_visit).date() if last_visit else None
        cards.append(
            detail_lines(
                b(item["name"]),
                f"Телефон: {esc(item.get('phone') or 'не указан')}",
                f"Клиент с: {date_short(created_date) if created_date else '—'}",
                f"Визитов: {item['appointments']} · завершено: {item['completed_appointments']}",
                f"Выручка: {b(money(item['revenue']))}",
                f"Последний визит: {date_short(last_visit_date) if last_visit_date else '—'}",
            )
        )

    page_count = max((data["total"] + data["limit"] - 1) // data["limit"], 1)
    text = block(
        title("Аналитика · Клиенты", _analytics_period_text(data["period"], period_days)),
        summary,
        block(*cards) if cards else "Клиентов пока нет.",
        i(f"Страница {page + 1} из {page_count}"),
    )
    return Screen(
        text,
        _analytics_back(
            page=page,
            total_pages=page_count,
            callback="analytics_clients_page",
        ) if page_count > 1 else _analytics_back(),
    )


def settings_menu() -> Screen:
    return Screen(
        block(
            title("Настройки"),
            "Профиль бизнеса и уведомления клиентам.",
        ),
        keyboard(
            [btn("Профиль бизнеса", "admin_business_profile")],
            [btn("Напоминания клиентам", "admin_edit_reminders")],
            nav(back="admin_back"),
        ),
    )


def broadcast_compose(recipients: int, error: str | None = None) -> Screen:
    return Screen(
        block(
            title("Рассылка клиентам"),
            f"Получателей: {b(recipients)}",
            "Отправьте текст, который получат клиенты этого бизнеса в личном чате с ботом.",
            error_line(error),
            i("Рассылка доступна только владельцу. Не отправляйте рекламные сообщения без согласия получателей."),
        ),
        keyboard(nav(cancel="broadcast_cancel", cancel_label="Отмена")),
    )


def broadcast_confirm(message: str, recipients: int, *, recipients_changed: bool = False) -> Screen:
    return Screen(
        block(
            title("Подтвердите рассылку"),
            "Текст сообщения:",
            detail_lines(esc(message)),
            f"Получателей: {b(recipients)}",
            (
                i("Список клиентов изменился после предпросмотра. Проверьте новое число получателей.")
                if recipients_changed
                else None
            ),
            i("После подтверждения сообщение будет отправлено всем клиентам бизнеса, для которых доступен Telegram ID."),
        ),
        keyboard(
            [success("Отправить", "broadcast_confirm")],
            [danger("Отменить", "broadcast_cancel")],
        ),
    )


def broadcast_finished(sent: int, failed: int) -> Screen:
    details = f"Успешно отправлено: {b(sent)}"
    if failed:
        details += f"\nНе удалось доставить: {b(failed)}"
    return Screen(
        notice("success" if not failed else "warning", "Рассылка завершена", details),
        keyboard(nav(back="admin_back")),
    )


def broadcast_no_recipients() -> Screen:
    return Screen(
        notice("info", "Нет получателей", "В этом бизнесе пока нет клиентов с Telegram ID."),
        keyboard(nav(back="admin_back")),
    )


def broadcast_cancelled() -> Screen:
    return Screen(
        notice("info", "Рассылка отменена"),
        keyboard(nav(back="admin_back")),
    )


def broadcast_sending(recipients: int, sent: int = 0, failed: int = 0) -> Screen:
    return Screen(
        notice(
            "info",
            "Рассылка выполняется",
            f"Отправлено: {b(sent)} из {b(recipients)}"
            + (f"\nНе доставлено: {b(failed)}" if failed else ""),
        ),
    )


def subscription_expired(business_id, admin_username: str | None) -> Screen:
    text = block(
        notice("warning", "Подписка закончилась",
               "Чтобы бот снова заработал, продлите подписку — это займёт пару минут."),
        detail_lines(f"ID вашего бизнеса: {mono(business_id)}"),
        i("Отправьте этот ID администратору, чтобы продлить подписку."),
    )
    return Screen(text, renew_markup(admin_username))


def _fmt_expires(raw) -> str:
    if not raw:
        return "—"
    try:
        d = datetime.fromisoformat(str(raw))
        return f"{d.day} {MONTHS_GEN[d.month - 1]} {d.year}"
    except ValueError:
        return str(raw)


def subscription_info(plan, expires, days_left, admin_username: str | None = None) -> Screen:
    days_text = "бессрочно" if days_left is None else _count(days_left, ("день", "дня", "дней"))
    soon = days_left is not None and days_left <= 7
    text = block(
        title("Подписка"),
        detail_lines(
            f"План: {b(plan or 'Бессрочный')}",
            f"Действует до: {b(_fmt_expires(expires))}",
            f"Осталось: {b(days_text)}",
        ),
        i("Скоро закончится — лучше продлить заранее.") if soon else None,
    )
    rows = []
    if soon and admin_username:
        rows.append([primary("Продлить подписку", url=f"https://t.me/{str(admin_username).lstrip('@')}")])
    rows.append(nav(back="admin_back"))
    return Screen(text, keyboard(*rows))


# ───────────────────────── Записи ─────────────────────────

FILTER_TITLES = {
    "today": "Записи на сегодня",
    "tomorrow": "Записи на завтра",
    "week": "Записи на неделю",
    "all": "Все записи",
    "unmarked": "Записи без отметки",
}


def appointments_menu(counts: dict) -> Screen:
    unmarked = counts["unmarked"]
    rows = [
        [primary("Обзор дня · мастера и время", "admin_day_grid")],
        [primary(f"Сегодня · {counts['today']}", "apt_filter:today"),
         btn(f"Завтра · {counts['tomorrow']}", "apt_filter:tomorrow")],
        [btn(f"Неделя · {counts['week']}", "apt_filter:week"),
         btn(f"Все · {counts['all']}", "apt_filter:all")],
        [btn(f"Без отметки · {unmarked}", "apt_filter:unmarked", style="danger" if unmarked else None)],
        [btn("История записей", "admin_appointment_history")],
        nav(back="admin_back"),
    ]
    hint = "Выберите, что хотите посмотреть."
    if unmarked:
        hint += f" Ждут отметки: {unmarked}."
    return Screen(title("Записи", hint), keyboard(*rows))


def empty_list(list_title: str) -> Screen:
    return Screen(
        title(list_title, "Здесь пока пусто."),
        keyboard(nav(back="admin_all_appointments", back_label="‹ К записям")),
    )


def appointment_list(appts: list[Appt], *, list_title: str, list_source: str, page: int,
                     per_page: int = 8, with_date: bool = True, hint: str | None = None) -> Screen:
    total_pages = max((len(appts) + per_page - 1) // per_page, 1)
    items = appts[page * per_page:(page + 1) * per_page]

    sub = _count(len(appts))
    if total_pages > 1:
        sub += f" · стр. {page + 1} из {total_pages}"
    text = block(title(list_title, sub), i(hint or "Нажмите на запись, чтобы открыть детали."))

    rows = []
    for a in items:
        stamp = f"{date_short(a.start.date())} {clock(a.start)}" if with_date else clock(a.start)
        dot = STATUS_DOT.get(a.status, "⚪")
        rows.append([btn(f"{dot} {stamp} · {a.client} · {a.service}", f"apt_card:{list_source}:{page}:{a.id}")])
    rows.append(pager(page, total_pages, lambda p: f"{list_source}_page:{p}"))
    rows.append(nav(back="admin_all_appointments", back_label="‹ К записям"))
    return Screen(text, keyboard(*rows))


def appointment_card(a: Appt, *, list_source: str, page, today: date | None = None) -> Screen:
    dot = STATUS_DOT.get(a.status, "⚪")
    status_text = STATUS_TEXT.get(a.status, a.status)
    span = f"{clock(a.start)}–{clock(a.end)}" if a.end else clock(a.start)
    phone = mono(a.phone) if a.phone else i("телефон не указан")

    text = block(
        f"{b(date_long(a.start.date(), today))}\n{dot} {esc(status_text)}",
        detail_lines(
            f"Время: {b(span)}",
            f"Услуга: {esc(a.service)}",
            f"Стоимость: {b(money(a.price))}",
            f"Мастер: {esc(a.staff)}",
        ),
        detail_lines(
            f"Клиент: {esc(a.client)}",
            f"Телефон: {phone}",
            f"Telegram: {tg_username_link(a.tg_username)}",
        ),
    )

    rows = []
    if list_source == "filter_unmarked":
        rows.append([
            success("Выполнено", f"admin_status_completed:{a.id}:{list_source}:{page}"),
            danger("Не пришёл", f"admin_status_no_show:{a.id}:{list_source}:{page}"),
        ])
    elif a.status == "scheduled" and list_source != "history":
        rows.append([danger("Отменить запись", f"admin_cancel_apt:{a.id}:{list_source}:{page}")])
    rows.append(nav(back=f"apt_list_back:{list_source}:{page}", back_label="‹ К списку"))
    return Screen(text, keyboard(*rows))


def confirm_cancel_apt(a: Appt, *, list_source: str, page, today: date | None = None) -> Screen:
    span = f"{clock(a.start)}–{clock(a.end)}" if a.end else clock(a.start)
    text = block(
        title("Отменить эту запись?"),
        detail_lines(
            f"Дата и время: {b(date_long(a.start.date(), today))}, {b(span)}",
            f"Клиент: {esc(a.client)}",
            f"Услуга: {esc(a.service)}",
            f"Мастер: {esc(a.staff)}",
        ),
        "Клиент автоматически получит уведомление об отмене. Это действие нельзя отменить.",
    )
    return Screen(text, keyboard([
        danger("Да, отменить", f"admin_confirm_cancel:{a.id}:{list_source}:{page}"),
        btn("Не отменять", f"apt_card:{list_source}:{page}:{a.id}"),
    ]))


def apt_cancelled() -> Screen:
    return Screen(
        notice("success", "Запись отменена", "Клиент получит уведомление автоматически."),
        keyboard([primary("К записям", "admin_all_appointments")], nav(home="admin_back")),
    )


# ───────────────────────── Сотрудники ─────────────────────

def staffs_menu(staffs: list[dict]) -> Screen:
    count_text = _count(len(staffs), ("человек", "человека", "человек"))
    text = block(
        title("Сотрудники", count_text),
        "Откройте сотрудника, чтобы посмотреть услуги, описание и фотографию.",
    ) if staffs else block(
        title("Сотрудники"),
        "Пока никого не добавили.",
        "Добавьте первого сотрудника, чтобы клиенты могли к нему записываться.",
    )
    rows = [
        [btn(
            f"{staff.get('name', 'Сотрудник')} — {staff.get('role') or 'без должности'}"
            + (
                " · в отпуске"
                if staff.get("inactive_from") is not None
                else " · неактивен"
                if staff.get("is_active") is False
                else ""
            ),
             f"admin_staff_card:{staff['id']}")]
        for staff in staffs
    ]
    rows.append([success("Добавить сотрудника", "admin_add_staff")])
    if staffs:
        rows.append([btn("Привязать услуги", "admin_assign_services")])
    rows.append(nav(back="admin_back"))
    return Screen(text, keyboard(*rows))


def admin_staff_detail(staff: dict, services: list[dict]) -> Screen:
    bio = (staff.get("bio") or "").strip()
    inactive_from = staff.get("inactive_from")
    is_active = staff.get("is_active", True) is not False
    is_available = is_active and inactive_from is None
    offered = [
        [btn(service.get("name", "Услуга"), f"admin_service_card:{service['id']}")]
        for service in services
    ]
    inactive_until = staff.get("inactive_until")
    if not is_active:
        status = "Статус: <b>уволен</b>"
    elif inactive_from is not None:
        interval = "без даты окончания" if not inactive_until else f"до {esc(str(inactive_until))}"
        status = f"Статус: <b>в отпуске</b> · с {esc(str(inactive_from))}, {interval}"
    else:
        status = "Статус: <b>активен</b>"
    text = block(
        title(staff.get("name") or "Сотрудник"),
        status,
        notice(
            "warning",
            "Нужна ручная активация",
            "⚠ После возвращения активируйте сотрудника вручную.",
        ) if inactive_from else None,
        f"Должность: {esc(staff.get('role') or 'не указана')}",
        f"<b>Описание</b>\n{esc(bio)}" if bio else "Описание не добавлено.",
        f"<b>Услуги</b> · {len(services)}",
        "Выберите услугу, чтобы открыть её карточку." if services else "Услуги пока не привязаны.",
    )
    rows = offered
    rows.extend([
        [btn("Изменить имя", f"edit_staff_field:{staff['id']}:name")],
        [btn("Изменить должность", f"edit_staff_field:{staff['id']}:role")],
        [btn("Изменить описание", f"edit_staff_field:{staff['id']}:bio")],
    ])
    if photo_reference(staff):
        rows.append([
            btn("Заменить фотографию", f"replace_staff_photo:{staff['id']}")
        ])
        rows.append([danger("Удалить фотографию", f"delete_staff_photo:{staff['id']}")])
    else:
        rows.append([
            success("Добавить фотографию", f"replace_staff_photo:{staff['id']}")
        ])
    if is_available:
        rows.append([btn("Оформить отпуск", f"staff_leave_start:{staff['id']}")])
        rows.append([danger("Уволить сотрудника", f"staff_dismiss:{staff['id']}")])
    else:
        rows.append([success("Активировать сотрудника", f"staff_activate:{staff['id']}")])
    rows.append([danger("Удалить сотрудника", f"delete_staff_{staff['id']}")])
    rows.append([btn("Привязать услуги", "admin_assign_services")])
    rows.append(nav(back="admin_manage_staffs", back_label="‹ К сотрудникам"))
    return Screen(text, keyboard(*rows), photo_url=photo_reference(staff))


def replace_staff_photo_prompt(staff: dict, error: str | None = None) -> Screen:
    staff_id = staff["id"]
    text = block(
        title("Фотография сотрудника", staff.get("name")),
        "Пришлите новое фото. Текущее фото останется, если загрузка не завершится.",
        error_line(error),
    )
    return Screen(
        text,
        keyboard(nav(cancel=f"cancel_staff_photo_update:{staff_id}")),
        photo_url=photo_reference(staff),
    )


def staff_leave_start(today: date, error: str | None = None) -> Screen:
    from datetime import timedelta

    tomorrow = today + timedelta(days=1)
    next_week = today + timedelta(days=7)
    return Screen(
        block(
            flow_header("Оформить отпуск", 1, 2),
            "Выберите первый день отсутствия или введите дату вручную.",
            i(f"Формат: ДД.ММ.ГГГГ, например {tomorrow.strftime('%d.%m.%Y')}"),
            error_line(error),
        ),
        keyboard(
            [
                btn("Сегодня", f"staff_leave_from:{today.isoformat()}"),
                btn("Завтра", f"staff_leave_from:{tomorrow.isoformat()}"),
                btn(f"Через неделю · {next_week:%d.%m}", f"staff_leave_from:{next_week.isoformat()}"),
            ],
            nav(cancel="admin_manage_staffs"),
        ),
    )


def staff_leave_end(start: date, today: date, error: str | None = None) -> Screen:
    from datetime import timedelta

    week = max(start, today) + timedelta(days=7)
    month = max(start, today) + timedelta(days=30)
    return Screen(
        block(
            flow_header("Оформить отпуск", 2, 2),
            f"Начало: {b(date_long(start))}",
            "Выберите последний день или оставьте отпуск без даты окончания.",
            i("Можно также ввести дату вручную в формате ДД.ММ.ГГГГ."),
            error_line(error),
        ),
        keyboard(
            [
                btn(f"На неделю · до {week:%d.%m}", f"staff_leave_until:{week.isoformat()}"),
                btn(f"На месяц · до {month:%d.%m}", f"staff_leave_until:{month.isoformat()}"),
            ],
            [primary("Без даты окончания", "staff_leave_until:none")],
            nav(cancel="admin_manage_staffs"),
        ),
    )


def staff_deactivation_preview(preview: dict, staff_id: int) -> Screen:
    permanent = preview.get("permanent") is True
    appointments = preview["appointments"]
    services = preview["services_to_deactivate"]
    kind = "Уволить сотрудника" if permanent else "Оформить отпуск"
    start = esc(str(preview.get("inactive_from") or "—"))
    end = preview.get("inactive_until")
    period = "постоянное увольнение" if permanent else (
        "без даты окончания" if end is None else f"до {esc(str(end))}"
    )
    appointment_lines = []
    for appointment in appointments[:8]:
        appointment_lines.append(
            f"• {esc(str(appointment['start_time']))} · "
            f"{esc(str(appointment['client_name']))} · {esc(str(appointment['service_name']))}"
        )
    if len(appointments) > 8:
        appointment_lines.append(f"…и ещё {len(appointments) - 8}")
    service_lines = [f"• {esc(str(service['name']))}" for service in services[:8]]
    if len(services) > 8:
        service_lines.append(f"…и ещё {len(services) - 8}")

    return Screen(
        block(
            title(f"Проверка: {kind.lower()}"),
            f"{'Режим' if permanent else 'Период'}: {b(start)} — {period}"
            if not permanent else f"Режим: {period}",
            f"<b>Будут затронуты записи · {len(appointments)}</b>",
            *(appointment_lines or ["Записей в этом периоде нет."]),
            f"<b>Услуги, которые будут отключены · {len(services)}</b>",
            *(service_lines or ["Услуги не будут отключены."]),
            notice(
                "warning",
                "Подтвердите действие",
                "Записи в этом периоде будут отменены, а клиенты получат уведомление."
                if appointments
                else "Новые записи к сотруднику станут недоступны на выбранный период.",
            ),
            "⚠ После возвращения сотрудника администратор должен активировать его вручную."
            if not permanent else None,
        ),
        keyboard(
            [danger("Подтвердить", f"staff_deactivate_confirm:{staff_id}")],
            [btn("Отмена", f"admin_staff_card:{staff_id}")],
        ),
    )


def staff_deactivation_done(
    staff_name: str,
    cancelled: int,
    disabled: int,
    *,
    staff_id: int,
    temporary: bool,
) -> Screen:
    return Screen(
        block(
            notice("success", "Сотрудник деактивирован", b(staff_name)),
            f"Отменено записей: {b(cancelled)}",
            f"Отключено услуг: {b(disabled)}",
            "По возвращении активируйте сотрудника вручную." if temporary else None,
        ),
        keyboard([btn("К сотруднику", f"admin_staff_card:{staff_id}")]),
    )


def staff_activated(staff_name: str, reactivated: int, staff_id: int) -> Screen:
    return Screen(
        block(
            notice("success", "Сотрудник активирован", b(staff_name)),
            f"Восстановлено услуг: {b(reactivated)}",
        ),
        keyboard([btn("К сотруднику", f"admin_staff_card:{staff_id}")]),
    )


def ask_staff_edit(staff: dict, field: str, error: str | None = None) -> Screen:
    labels = {
        "name": ("Имя", staff.get("name") or "", "Отправьте новое имя (от 1 до 120 символов)."),
        "role": ("Должность", staff.get("role") or "", "Отправьте новую должность (от 1 до 120 символов)."),
        "bio": (
            "Описание",
            staff.get("bio") or "не задано",
            "Отправьте новое описание до 2000 символов. Чтобы очистить поле, отправьте дефис (-).",
        ),
    }
    label, current, instruction = labels[field]
    return Screen(
        block(
            title(f"Изменить: {label.lower()}"),
            f"Сотрудник: {b(staff.get('name') or '')}",
            f"Сейчас: {esc(current)}",
            instruction,
            error_line(error),
        ),
        keyboard(nav(cancel=f"admin_staff_card:{staff['id']}")),
    )


def ask_staff_name(error: str | None = None) -> Screen:
    text = block(flow_header("Новый сотрудник", 1, 4), "Введите имя сотрудника", error_line(error))
    return Screen(text, keyboard(nav(cancel="admin_manage_staffs")))


def ask_staff_role(name: str, error: str | None = None) -> Screen:
    text = block(
        flow_header("Новый сотрудник", 2, 4),
        detail_lines(f"Имя: {b(name)}"),
        "Введите должность",
        i("Например: Мастер, Парикмахер, Барбер"),
        error_line(error),
    )
    return Screen(text, keyboard(nav(cancel="admin_manage_staffs")))


def ask_staff_bio(name: str, role: str, error: str | None = None) -> Screen:
    text = block(
        flow_header("Новый сотрудник", 3, 4),
        detail_lines(f"Имя: {b(name)}", f"Должность: {esc(role)}"),
        "Введите описание сотрудника",
        i("Например: опыт работы, специализация или образование. Можно пропустить."),
        error_line(error),
    )
    return Screen(text, keyboard([btn("Пропустить", "skip_staff_bio")],
                                 nav(cancel="admin_manage_staffs")))


def ask_staff_photo(name: str, error: str | None = None) -> Screen:
    text = block(
        notice("success", "Сотрудник добавлен", b(name)),
        "Пришлите фотографию сотрудника или пропустите этот шаг.",
        error_line(error),
    )
    return Screen(text, keyboard([btn("Пропустить", "skip_staff_photo")],
                                 nav(cancel="admin_manage_staffs")))


def staff_added(name: str, role: str) -> Screen:
    text = block(
        notice("success", "Сотрудник добавлен"),
        detail_lines(f"Имя: {b(name)}", f"Должность: {esc(role)}"),
        "Чтобы клиенты могли записаться к нему, привяжите подходящие услуги.",
    )
    return Screen(text, keyboard([primary("Привязать услуги", "admin_assign_services")],
                                 [btn("К сотрудникам", "admin_manage_staffs")]))


def staff_photo_list(staffs: list[dict]) -> Screen:
    rows = [
        [btn(f"{staff['name']} · {'Фото есть' if photo_reference(staff) else 'Без фото'}",
             f"manage_staff_photo:{staff['id']}")]
        for staff in staffs
    ]
    return Screen(title("Фотографии сотрудников", "Выберите сотрудника."),
                  keyboard(*rows, nav(back="admin_manage_staffs")))


def staff_photo_card(staff: dict) -> Screen:
    return admin_staff_detail(staff, [])


def staff_empty(heading: str, body: str, *, add: bool = False) -> Screen:
    rows = []
    if add:
        rows.append([success("Добавить сотрудника", "admin_add_staff")])
    rows.append(nav(back="admin_manage_staffs", back_label="‹ К сотрудникам"))
    return Screen(title(heading, body), keyboard(*rows))


def staff_delete_list(staffs: list[dict]) -> Screen:
    rows = [[btn(f"{s['name']} · {s['role']}", f"delete_staff_{s['id']}")] for s in staffs]
    return Screen(title("Удаление сотрудника", "Кого удалить?"),
                  keyboard(*rows, nav(back="admin_manage_staffs")))


def staff_delete_confirm(staff: dict, *, back: str = "admin_manage_staffs") -> Screen:
    text = block(
        title("Удалить сотрудника?"),
        detail_lines(f"Имя: {b(staff['name'])}", f"Должность: {esc(staff['role'])}"),
        "Это действие нельзя отменить. Привязки к услугам и история записей будут сохранены, "
        "но новые записи к этому сотруднику станут недоступны.",
    )
    return Screen(text, keyboard(
        [danger("Да, удалить", f"delete_staff_confirmed_{staff['id']}")],
        [btn("Отмена", back)],
    ))


def staff_deleted() -> Screen:
    return Screen(notice("success", "Сотрудник удалён"),
                  keyboard([btn("К сотрудникам", "admin_manage_staffs")]))


def assign_staff_list(staffs: list[dict]) -> Screen:
    rows = [[btn(f"{s['name']} · {s['role']}", f"assign_staff_{s['id']}")] for s in staffs]
    return Screen(title("Привязка услуг", "К какому сотруднику привязать услуги?"),
                  keyboard(*rows, nav(back="admin_manage_staffs")))


def assign_services(services: list[dict], selected: list[int]) -> Screen:
    rows = []
    for s in services:
        on = s["id"] in selected
        label = f"{'✓  ' if on else ''}{s['name']} · {money(s['price'])}"
        rows.append([btn(label, f"toggle_service_{s['id']}", style="primary" if on else None)])
    n = len(selected)
    rows.append([success(f"Сохранить · {n}", "save_staff_services")])
    rows.append(nav(back="admin_assign_services"))
    text = title(
        "Выберите услуги",
        "Отметьте услуги сотрудника. Снимите отметку, чтобы отвязать услугу; "
        "изменения применятся после сохранения.",
    )
    return Screen(text, keyboard(*rows))


def assign_saved(count: int) -> Screen:
    return Screen(
        notice("success", "Привязки сохранены", f"Услуг у сотрудника: {b(count)}"),
        keyboard([btn("К сотрудникам", "admin_manage_staffs")]),
    )


# ───────────────────────── Услуги ─────────────────────────

SERVICE_STEPS = 4


def services_menu(services: list[dict]) -> Screen:
    count_text = _count(len(services), ("услуга", "услуги", "услуг"))
    text = block(
        title("Услуги", count_text),
        "Откройте услугу, чтобы посмотреть описание, мастеров и фотографию.",
    ) if services else block(
        title("Услуги"),
        "Пока ни одной услуги не добавлено.",
        "Добавьте первую услугу, чтобы клиенты могли на неё записываться.",
    )
    rows = [
        [btn(
            f"{service.get('name', 'Услуга')} — {money(service.get('price', 0))}",
            f"admin_service_card:{service['id']}",
        )]
        for service in services
    ]
    rows.append([success("Добавить услугу", "admin_add_service")])
    rows.append(nav(back="admin_back"))
    return Screen(text, keyboard(*rows))


def admin_service_detail(service: dict, staffs: list[dict]) -> Screen:
    description = (service.get("description") or "").strip()
    staff_rows = [
        [btn(
            f"{staff.get('name', 'Сотрудник')} — {staff.get('role') or 'без должности'}",
            f"admin_staff_card:{staff['id']}",
        )]
        for staff in staffs
    ]
    text = block(
        title(service.get("name") or "Услуга"),
        f"Стоимость: {b(money(service.get('price')))}",
        f"Длительность: {esc(mins(service.get('duration_minutes')))}",
        f"<b>Описание</b>\n{esc(description)}" if description else "Описание не добавлено.",
        f"<b>Мастера</b> · {len(staffs)}",
        "Выберите мастера, чтобы открыть его карточку." if staffs else "Мастера пока не привязаны.",
    )
    rows = [
        [btn("Изменить название", f"edit_service_field:{service['id']}:name")],
        [btn("Изменить цену", f"edit_service_field:{service['id']}:price"),
         btn("Изменить длительность", f"edit_service_field:{service['id']}:duration_minutes")],
        [btn("Изменить описание", f"edit_service_field:{service['id']}:description")],
        *staff_rows,
    ]
    if photo_reference(service):
        rows.append([
            btn("Заменить фотографию", f"replace_service_photo:{service['id']}")
        ])
        rows.append([danger("Удалить фотографию", f"delete_service_photo:{service['id']}")])
    else:
        rows.append([
            success("Добавить фотографию", f"replace_service_photo:{service['id']}")
        ])
    rows.append([danger("Удалить услугу", f"delete_service_{service['id']}")])
    rows.append([btn("Привязать мастеров", "admin_assign_services")])
    rows.append(nav(back="admin_manage_services", back_label="‹ К услугам"))
    return Screen(text, keyboard(*rows), photo_url=photo_reference(service))


def replace_service_photo_prompt(service: dict, error: str | None = None) -> Screen:
    service_id = service["id"]
    text = block(
        title("Фотография услуги", service.get("name")),
        "Пришлите новое фото. Текущее фото останется, если загрузка не завершится.",
        error_line(error),
    )
    return Screen(
        text,
        keyboard(nav(cancel=f"cancel_service_photo_update:{service_id}")),
        photo_url=photo_reference(service),
    )


def ask_service_edit(service: dict, field: str, error: str | None = None) -> Screen:
    labels = {
        "name": ("Название", service.get("name") or "", "Отправьте новое название."),
        "price": ("Цена", str(service.get("price", "")), "Отправьте новую цену целым числом, не меньше 0."),
        "duration_minutes": (
            "Длительность",
            str(service.get("duration_minutes", "")),
            "Отправьте длительность в минутах (от 1 до 1440).",
        ),
        "description": (
            "Описание",
            service.get("description") or "не задано",
            "Отправьте новое описание. Чтобы очистить поле, отправьте дефис (-).",
        ),
    }
    label, current, instruction = labels[field]
    return Screen(
        block(
            title(f"Изменить: {label.lower()}"),
            f"Услуга: {b(service.get('name') or '')}",
            f"Сейчас: {esc(current)}",
            instruction,
            error_line(error),
        ),
        keyboard(nav(cancel=f"admin_service_card:{service['id']}")),
    )


def _service_card(name=None, price=None, duration=None) -> str | None:
    lines = []
    if name:
        lines.append(f"Услуга: {b(name)}")
    if price is not None:
        lines.append(f"Стоимость: {b(money(price))}")
    if duration is not None:
        lines.append(f"Длительность: {esc(mins(duration))}")
    return detail_lines(*lines) if lines else None


def ask_service_name(error: str | None = None) -> Screen:
    text = block(flow_header("Новая услуга", 1, SERVICE_STEPS), "Введите название услуги", error_line(error))
    return Screen(text, keyboard(nav(cancel="admin_manage_services")))


def ask_service_price(name: str, error: str | None = None) -> Screen:
    text = block(
        flow_header("Новая услуга", 2, SERVICE_STEPS),
        _service_card(name),
        "Введите стоимость в рублях",
        i("Только число, например: 500"),
        error_line(error),
    )
    return Screen(text, keyboard(nav(cancel="admin_manage_services")))


DURATION_PRESETS = (30, 45, 60, 90, 120)


def ask_service_duration(name: str, price, error: str | None = None) -> Screen:
    text = block(
        flow_header("Новая услуга", 3, SERVICE_STEPS),
        _service_card(name, price),
        "Сколько длится услуга?",
        i("Выберите вариант или введите число минут."),
        error_line(error),
    )
    presets = [btn(mins(m), f"svc_dur:{m}") for m in DURATION_PRESETS]
    return Screen(text, keyboard(*chunk(presets, 3), nav(cancel="admin_manage_services")))


def ask_service_description(name: str, price, duration, error: str | None = None) -> Screen:
    text = block(
        flow_header("Новая услуга", 4, SERVICE_STEPS),
        _service_card(name, price, duration),
        "Добавьте короткое описание услуги",
        i("Или нажмите «Пропустить»."),
        error_line(error),
    )
    return Screen(text, keyboard([btn("Пропустить", "skip_service_description")],
                                 nav(cancel="admin_manage_services")))


def ask_service_photo(name: str, error: str | None = None) -> Screen:
    text = block(
        notice("success", "Услуга добавлена", b(name)),
        "Пришлите фотографию услуги или пропустите этот шаг.",
        error_line(error),
    )
    return Screen(text, keyboard([btn("Пропустить", "skip_service_photo")],
                                 nav(cancel="admin_manage_services")))


def service_added(name: str, price, duration) -> Screen:
    text = block(
        notice("success", "Услуга добавлена"),
        _service_card(name, price, duration),
        "Теперь можно привязать её к сотрудникам, чтобы клиенты могли на неё записаться.",
    )
    return Screen(text, keyboard([primary("Привязать к сотруднику", "admin_assign_services")],
                                 [btn("К услугам", "admin_manage_services")]))


def service_empty(heading: str, body: str) -> Screen:
    return Screen(title(heading, body),
                  keyboard(nav(back="admin_manage_services", back_label="‹ К услугам")))


def service_delete_list(services: list[dict]) -> Screen:
    rows = [[btn(f"{s['name']} · {money(s['price'])}", f"delete_service_{s['id']}")] for s in services]
    return Screen(title("Удаление услуги", "Какую услугу удалить?"),
                  keyboard(*rows, nav(back="admin_manage_services")))


def service_delete_confirm(service: dict, *, back: str = "admin_manage_services") -> Screen:
    text = block(
        title("Удалить услугу?"),
        _service_card(service["name"], service["price"], service["duration_minutes"]),
        "Это действие нельзя отменить. Уже существующие записи на эту услугу не пострадают.",
    )
    return Screen(text, keyboard(
        [danger("Да, удалить", f"delete_service_confirmed_{service['id']}")],
        [btn("Отмена", back)],
    ))


def service_deleted() -> Screen:
    return Screen(notice("success", "Услуга удалена"),
                  keyboard([btn("К услугам", "admin_manage_services")]))


def service_photo_list(services: list[dict]) -> Screen:
    rows = [
        [btn(f"{service['name']} · {'Фото есть' if photo_reference(service) else 'Без фото'}",
             f"manage_service_photo:{service['id']}")]
        for service in services
    ]
    return Screen(title("Фотографии услуг", "Выберите услугу."),
                  keyboard(*rows, nav(back="admin_manage_services")))


def service_photo_card(service: dict) -> Screen:
    return admin_service_detail(service, [])


# ───────────────────── Создание записи админом ────────────

def book_no_services() -> Screen:
    return Screen(
        notice("info", "Сначала нужны услуги и сотрудники",
               "Добавьте хотя бы одну услугу, прежде чем создавать запись вручную."),
        keyboard([success("Добавить услугу", "admin_add_service")], nav(back="admin_back")),
    )


def book_services(services: list[dict]) -> Screen:
    rows = [
        [btn(f"{s['name']} · {money(s['price'])} · {mins(s['duration_minutes'])}", f"admin_book_service:{s['id']}")]
        for s in services
    ]
    text = block(flow_header(BOOK_TITLE, 1, BOOK_STEPS), "Выберите услугу")
    return Screen(text, keyboard(*rows, nav(cancel="admin_book_cancel")))


def book_no_staff() -> Screen:
    return Screen(
        notice("info", "Нет мастеров для этой услуги",
               "Привяжите сотрудника к услуге, прежде чем создавать запись."),
        keyboard([primary("Привязать услуги", "admin_assign_services")], nav(back="admin_back")),
    )


def book_staffs(staffs: list[dict], *, service, price, duration) -> Screen:
    rows = [[btn(f"{s['name']} · {s['role']}", f"admin_book_staff:{s['id']}")] for s in staffs]
    text = block(
        flow_header(BOOK_TITLE, 2, BOOK_STEPS),
        _summary(service=service, price=price, duration=duration),
        "Выберите мастера",
    )
    return Screen(text, keyboard(*rows, nav(back="admin_create_appointment", cancel="admin_book_cancel")))


def book_no_days() -> Screen:
    return Screen(
        notice("info", "Нет свободных слотов", "У этого мастера нет свободного времени на ближайший месяц."),
        keyboard(nav(back="admin_create_appointment", back_label="‹ К услугам", home="admin_back")),
    )


def book_dates(days: list[tuple[date, object]], *, service_id, service, price, duration, staff) -> Screen:
    """days: [(date, slots_count | None)] — не больше 14 ближайших."""
    buttons = []
    for d, count in days[:14]:
        label = f"{WEEKDAYS_SHORT[d.weekday()]} {d.day} {MONTHS_GEN[d.month - 1][:3]}"
        if count not in (None, "?"):
            label += f" · {count}"
        buttons.append(btn(label, f"admin_book_date:{d.isoformat()}"))
    text = block(
        flow_header(BOOK_TITLE, 3, BOOK_STEPS),
        _summary(service=service, price=price, duration=duration, staff=staff),
        "Выберите дату",
        i("Цифра рядом с датой — сколько свободных окон."),
    )
    return Screen(text, keyboard(*chunk(buttons, 2),
                                 nav(back=f"admin_book_service:{service_id}", cancel="admin_book_cancel")))


def book_no_slots() -> Screen:
    return Screen(
        notice("info", "На эту дату нет свободных мест", "Выберите другой день."),
        keyboard(nav(home="admin_back")),
    )


def book_slots(times: list[str], *, staff_id, service, price, duration, staff, day: date,
               today: date | None = None) -> Screen:
    n = len(times)
    text = block(
        flow_header(BOOK_TITLE, 4, BOOK_STEPS),
        _summary(service=service, price=price, duration=duration, staff=staff, day=day, today=today),
        "Выберите время",
        i(f"Свободно: {n} {plural(n, ('окно', 'окна', 'окон'))}"),
    )
    markup = slots_markup(
        times,
        back=f"admin_book_staff:{staff_id}",
        cancel="admin_book_cancel",
        back_label="‹ К датам",
        item_data=lambda idx: f"admin_book_time:{idx}",
    )
    return Screen(text, markup)


def book_ask_name(*, service, price, duration, staff, day: date, slot: str,
                  today: date | None = None, error: str | None = None) -> Screen:
    text = block(
        flow_header(BOOK_TITLE, 5, BOOK_STEPS),
        _summary(service=service, price=price, duration=duration, staff=staff,
                 day=day, slot=slot, today=today),
        "Имя клиента",
        i("Введите имя, на которое оформляем запись."),
        error_line(error),
    )
    return Screen(text, keyboard(nav(cancel="admin_book_cancel")))


def book_ask_phone(*, name: str, service, price, duration, staff, day: date, slot: str,
                   today: date | None = None, error: str | None = None) -> Screen:
    text = block(
        flow_header(BOOK_TITLE, 5, BOOK_STEPS),
        _summary(service=service, price=price, duration=duration, staff=staff,
                 day=day, slot=slot, today=today),
        f"Клиент: {b(name)}\nВведите номер телефона клиента.",
        i("Например: +79991234567"),
        error_line(error),
    )
    return Screen(text, keyboard(nav(cancel="admin_book_cancel")))


def book_done(*, service, staff, client, start, end, today: date | None = None) -> Screen:
    text = block(
        notice("success", "Запись создана"),
        detail_lines(
            f"Услуга: {b(service)}",
            f"Дата: {esc(date_long(start.date(), today))}",
            f"Время: {clock(start)}–{clock(end)}",
            f"Мастер: {esc(staff)}",
            f"Клиент: {esc(client)}",
        ),
    )
    return Screen(text, keyboard(
        [primary("К записям", "admin_all_appointments"), success("Ещё одну", "admin_create_appointment")],
        nav(home="admin_back"),
    ))


def book_limit() -> Screen:
    return Screen(
        notice("warning", "У клиента уже максимум активных записей",
               "Отмените одну из существующих записей клиента, прежде чем создавать новую."),
        keyboard([primary("К записям", "admin_all_appointments")], nav(home="admin_back")),
    )


# ───────────────────────── График работы ──────────────────

_WEEKDAY_NAMES = (
    "Понедельник", "Вторник", "Среда", "Четверг",
    "Пятница", "Суббота", "Воскресенье",
)


def _time_text(value) -> str:
    return str(value)[:5] if value else "не задано"


def schedule_menu(settings: dict | None = None, business_name: str | None = None) -> Screen:
    settings = settings or {}
    weekend_days = settings.get("weekend_days") or []
    weekend_text = ", ".join(_WEEKDAY_NAMES[day] for day in weekend_days) if weekend_days else "нет"
    text = block(
        title("График работы", business_name),
        f"Рабочее время: {b(_time_text(settings.get('working_time_start')))}–"
        f"{b(_time_text(settings.get('working_time_end')))}",
        f"Перерыв: {b(_time_text(settings.get('break_start')))}–"
        f"{b(_time_text(settings.get('break_end')))}",
        f"Выходные: {esc(weekend_text)}",
        "Особые даты настраиваются отдельно.",
    )
    return Screen(text, keyboard(
        [btn("Рабочее время", "admin_edit_working_hours"), btn("Перерыв", "admin_edit_break")],
        [btn("Выходные дни", "admin_edit_weekend_days")],
        [success("Добавить исключение", "admin_add_exception")],
        [btn("Список исключений", "admin_list_exceptions")],
        nav(back="admin_back"),
    ))


REMINDER_PRESETS = (
    (1440, "За 24 часа"),
    (120, "За 2 часа"),
    (60, "За 1 час"),
    (30, "За 30 минут"),
    (15, "За 15 минут"),
)


def reminder_intervals_screen(selected: list[int]) -> Screen:
    selected_set = set(selected)
    supported = {minutes for minutes, _ in REMINDER_PRESETS}
    unsupported = sorted(selected_set - supported, reverse=True)
    rows = [
        [btn(
            f"{'✓ ' if minutes in selected_set else ''}{label}",
            f"reminder_toggle:{minutes}",
            style="primary" if minutes in selected_set else None,
        )]
        for minutes, label in REMINDER_PRESETS
    ]
    rows.append([btn("Отключить все напоминания", "reminder_clear")])
    rows.append([success("Сохранить интервалы", "reminder_save")])
    rows.append(nav(back="admin_settings"))
    return Screen(
        block(
            title("Напоминания клиентам"),
            "Выберите, за сколько до записи отправлять напоминание.",
            f"Сохранённые интервалы: {', '.join(f'{value} мин.' for value in selected) or 'не заданы'}.",
            (
                i(
                    "Неизвестные Gateway интервалы сохранятся при обычном сохранении. "
                    "Для полного сброса нажмите «Отключить все напоминания»."
                )
                if unsupported
                else i("При сохранении будет записан весь выбранный список.")
            ),
        ),
        keyboard(*rows),
    )


def reminders_saved(selected: list[int]) -> Screen:
    by_value = dict(REMINDER_PRESETS)
    labels = [by_value.get(value, f"За {value} мин.") for value in selected]
    return Screen(
        notice(
            "success",
            "Настройки напоминаний сохранены",
            ", ".join(labels) if labels else "Напоминания отключены.",
        ),
        keyboard([btn("К настройкам", "admin_settings")]),
    )


def business_profile_screen(name: str | None, bio: dict | str | None) -> Screen:
    sections = business_bio_sections(bio)
    text = block(
        title("О бизнесе"),
        f"<b>Название</b>\n{esc(name or 'Не задано')}",
        *(sections or ["Описание, адрес и контакты пока не добавлены."]),
    )
    return Screen(text, keyboard(
        [btn("Изменить название", "admin_edit_business_name")],
        [btn("Изменить описание", "admin_edit_business_bio")],
        [btn("Изменить адрес", "admin_edit_business_address")],
        [btn("Изменить контакты", "admin_edit_business_contacts")],
        [btn("Очистить описание", "admin_clear_business_bio")],
        nav(back="admin_settings"),
    ))


def ask_business_name(current: str | None, error: str | None = None) -> Screen:
    return Screen(
        block(title("Название бизнеса"), f"Текущее название: {esc(current or 'не задано')}",
              "Отправьте новое название (от 2 до 50 символов).", error_line(error)),
        keyboard(nav(cancel="admin_settings")),
    )


def ask_business_profile_field(
    field: str,
    current: str | None,
    error: str | None = None,
) -> Screen:
    labels = {
        "description": "Описание",
        "address": "Адрес",
        "contacts": "Контакты",
    }
    label = labels.get(field, "Данные бизнеса")
    return Screen(
        block(title(label), f"Сейчас:\n{esc(current.strip())}" if current and current.strip() else "Пока не задано.",
              "Отправьте новое значение. Чтобы очистить поле, отправьте дефис (-).",
              error_line(error)),
        keyboard(nav(cancel="admin_business_profile")),
    )


def ask_business_bio(current: str | None, error: str | None = None) -> Screen:
    return ask_business_profile_field("description", current, error)


def ask_working_hours(settings: dict | None = None, error: str | None = None) -> Screen:
    settings = settings or {}
    current = (
        f"{_time_text(settings.get('working_time_start'))} "
        f"{_time_text(settings.get('working_time_end'))}"
    )
    return Screen(
        block(title("Рабочее время"), f"Сейчас: {esc(current)}",
              "Введите начало и конец через пробел, например 09:00 18:00.",
              error_line(error)),
        keyboard(nav(cancel="admin_manage_schedule")),
    )


def ask_business_break(settings: dict | None = None, error: str | None = None) -> Screen:
    settings = settings or {}
    start, end = settings.get("break_start"), settings.get("break_end")
    current = f"{_time_text(start)}–{_time_text(end)}" if start or end else "не установлен"
    return Screen(
        block(title("Перерыв"), f"Сейчас: {esc(current)}",
              "Введите начало и конец перерыва через пробел, например 13:00 14:00.",
              error_line(error)),
        keyboard([btn("Убрать перерыв", "admin_clear_business_break")],
                 nav(cancel="admin_manage_schedule")),
    )


def weekend_days_screen(selected_days: list[int], error: str | None = None) -> Screen:
    selected = set(selected_days)
    rows = [
        [btn(
            f"{'✓ ' if day in selected else ''}{name}",
            f"business_weekend_toggle_{day}",
            style="primary" if day in selected else None,
        )]
        for day, name in enumerate(_WEEKDAY_NAMES)
    ]
    rows.append([success(f"Сохранить выходные · {len(selected)}", "admin_save_weekend_days")])
    rows.append(nav(cancel="admin_manage_schedule"))
    return Screen(
        block(title("Выходные дни"), "Отметьте дни, когда бизнес не работает.",
              error_line(error)),
        keyboard(*rows),
    )


def ask_exception_date(today: date, error: str | None = None) -> Screen:
    from datetime import timedelta

    quick = []
    for offset in range(3):
        d = today + timedelta(days=offset)
        label = ("Сегодня", "Завтра")[offset] if offset < 2 else f"{WEEKDAYS_SHORT[d.weekday()]}, {d.day}"
        quick.append(btn(label, f"exc_date:{d.isoformat()}"))
    example = (today + timedelta(days=1)).strftime("%d.%m.%Y")
    text = block(
        flow_header("Новое исключение", 1, 2),
        "Выберите дату или введите её вручную",
        i(f"Формат: ДД.ММ.ГГГГ, например {example}"),
        error_line(error),
    )
    return Screen(text, keyboard(quick, nav(cancel="admin_manage_schedule")))


def choose_exception_type(day: date, today: date | None = None) -> Screen:
    text = block(
        flow_header("Новое исключение", 2, 2),
        detail_lines(f"Дата: {b(date_long(day, today))}"),
        "Каким будет этот день?",
    )
    return Screen(text, keyboard(
        [btn("Выходной — не работаем", "exception_type_nonworking")],
        [primary("Особое время работы", "exception_type_custom")],
        nav(cancel="admin_manage_schedule"),
    ))


def ask_custom_start(day: date | None = None, error: str | None = None) -> Screen:
    text = block(
        title("Особое время работы"),
        detail_lines(f"Дата: {b(date_long(day))}") if day else None,
        "Введите время начала работы",
        i("Формат ЧЧ:ММ, например 10:00"),
        error_line(error),
    )
    return Screen(text, keyboard(nav(cancel="admin_manage_schedule")))


def ask_custom_end(start: str, day: date | None = None, error: str | None = None) -> Screen:
    text = block(
        title("Особое время работы"),
        detail_lines(
            *(([f"Дата: {b(date_long(day))}"] if day else []) + [f"Начало: {b(start)}"])
        ),
        "Введите время окончания работы",
        i("Формат ЧЧ:ММ, например 16:00"),
        error_line(error),
    )
    return Screen(text, keyboard(nav(cancel="admin_manage_schedule")))


def _after_exception_markup():
    return keyboard([primary("К списку исключений", "admin_list_exceptions")], nav(home="admin_back"))


def exception_off_saved(day: date, today: date | None = None) -> Screen:
    return Screen(
        block(
            notice("success", "Выходной добавлен"),
            detail_lines(f"Дата: {b(date_long(day, today))}", "Режим: не работаем"),
        ),
        _after_exception_markup(),
    )


def exception_custom_saved(day: date, start: str, end: str, today: date | None = None) -> Screen:
    return Screen(
        block(
            notice("success", "Особое время добавлено"),
            detail_lines(
                f"Дата: {b(date_long(day, today))}",
                f"Время работы: {esc(start)}–{esc(end)}",
            ),
        ),
        _after_exception_markup(),
    )


def exceptions_list(exceptions: list[dict], today: date | None = None) -> Screen:
    if not exceptions:
        return Screen(
            block(title("Исключения в графике"),
                  "Пока ни одного исключения нет — бизнес работает по обычному графику."),
            keyboard([success("Добавить", "admin_add_exception")], nav(back="admin_manage_schedule")),
        )

    lines, buttons = [], []
    for exc in exceptions:
        d = datetime.strptime(exc["date"], "%Y-%m-%d").date()
        if exc.get("is_working"):
            status = f"{exc.get('custom_start_time')}–{exc.get('custom_end_time')}"
        else:
            status = "выходной"
        lines.append(f"{b(day_label(d, today))} · {esc(status)}")
        buttons.append(btn(f"Удалить · {date_short(d)}", f"delete_exception_{exc['id']}"))

    n = len(exceptions)
    text = block(title("Исключения в графике", _count(n, ("день", "дня", "дней"))), detail_lines(*lines))
    return Screen(text, keyboard(
        *chunk(buttons, 2),
        [success("Добавить", "admin_add_exception")],
        nav(back="admin_manage_schedule"),
    ))


def service_empty_for_assign() -> Screen:
    return Screen(
        title("Привязка услуг", "Сначала добавьте хотя бы одну услугу."),
        keyboard([success("Добавить услугу", "admin_add_service")],
                 nav(back="admin_assign_services")),
    )
