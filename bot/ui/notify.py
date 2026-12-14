"""Уведомления, которые бот присылает сам (события backend)."""

from __future__ import annotations

from .admin import renew_markup
from .core import (
    Screen,
    b,
    block,
    btn,
    detail_lines,
    esc,
    keyboard,
    mono,
    notice,
    primary,
    tg_username_link,
)


def _val(payload: dict, key: str) -> str:
    value = payload.get(key)
    return "—" if value is None else str(value)


def _appt_card(payload: dict, time_display: str, *, with_client: bool, staff_label: str = "Мастер") -> str:
    lines = []
    if with_client:
        lines.append(f"Клиент: {b(_val(payload, 'client_name'))}")
        lines.append(
            f"Телефон: {mono(_val(payload, 'client_phone'))}"
            if payload.get("client_phone")
            else "Телефон: не указан"
        )
        lines.append(
            f"Telegram: {tg_username_link(payload.get('client_tg_username'))}"
        )
    lines.append(f"Услуга: {esc(_val(payload, 'service_name'))}")
    lines.append(f"{staff_label}: {esc(_val(payload, 'staff_name'))}")
    lines.append(f"Дата и время: {esc(_val(payload, 'date'))} · {esc(time_display)}")
    return detail_lines(*lines)


def new_appointment_owner(payload: dict, time_display: str) -> Screen:
    return Screen(
        block(notice("info", "Новая запись"), _appt_card(payload, time_display, with_client=True, staff_label="Сотрудник")),
        keyboard([primary("Все записи", "admin_all_appointments")]),
    )


def rescheduled_appointment_owner(
    payload: dict,
    previous_time_display: str,
    new_time_display: str,
) -> Screen:
    return Screen(
        block(
            notice("info", "Клиент перенёс запись"),
            detail_lines(
                f"Клиент: {b(_val(payload, 'client_name'))}",
                f"Телефон: {mono(_val(payload, 'client_phone'))}"
                if payload.get("client_phone")
                else "Телефон: не указан",
                f"Telegram: {tg_username_link(payload.get('client_tg_username'))}",
                f"Услуга: {esc(_val(payload, 'service_name'))}",
                f"Мастер: {esc(_val(payload, 'staff_name'))}",
                f"Было: {esc(previous_time_display)}",
                f"Стало: {esc(new_time_display)}",
            ),
        ),
        keyboard([primary("Все записи", "admin_all_appointments")]),
    )


def cancelled_by_client_owner(payload: dict, time_display: str) -> Screen:
    return Screen(
        block(notice("warning", "Клиент отменил запись"), _appt_card(payload, time_display, with_client=True)),
        keyboard([primary("Все записи", "admin_all_appointments")]),
    )


def cancelled_by_admin_client(payload: dict, time_display: str) -> Screen:
    text = block(
        notice("warning", "Ваша запись отменена"),
        _appt_card(payload, time_display, with_client=False),
        "Если у вас есть вопросы, свяжитесь с нами.",
    )
    return Screen(text, keyboard([primary("Записаться снова", "book_service")]))


def staff_unavailable_client(payload: dict, date_display: str, time_display: str) -> Screen:
    text = block(
        notice("warning", "Запись отменена"),
        _appt_card(
            {
                **payload,
                "date": date_display,
            },
            time_display,
            with_client=False,
            staff_label="Сотрудник",
        ),
        "Вы можете записаться на эту услугу к другому сотруднику.",
    )
    return Screen(
        text,
        keyboard([primary("Выбрать другого сотрудника", f"rebook_service:{payload['service_id']}")]),
    )


def reminder_client_markup(inline_keyboard: list | None = None):
    """Кнопки backend-события; fallback для старого формата напоминаний."""
    rows = []
    for row in inline_keyboard or []:
        if not isinstance(row, list):
            continue
        buttons = [
            btn(item["text"], item["callback_data"])
            for item in row
            if isinstance(item, dict)
            and isinstance(item.get("text"), str)
            and isinstance(item.get("callback_data"), str)
            and len(item["callback_data"].encode("utf-8")) <= 64
        ]
        if buttons:
            rows.append(buttons)
    if rows:
        return keyboard(*rows)
    return keyboard([btn("Мои записи", "my_appointments")])


def review_request_markup(appointment_id: int):
    return keyboard([btn("Не оставлять отзыв", f"review_skip:{appointment_id}")])


def subscription_expiring_owner(expires_text: str, plan, days_left, admin_username: str | None) -> Screen:
    text = block(
        notice("warning", "Подписка скоро истекает"),
        detail_lines(
            f"Действует до: {b(expires_text)}",
            f"План: {b(plan if plan is not None else '—')}",
            f"Осталось: {b(days_left if days_left is not None else '—')} дн.",
        ),
        "Продлите подписку заранее, чтобы не потерять доступ к функциям.",
    )
    return Screen(text, renew_markup(admin_username))


def subscription_expired_owner(expired_at, plan, admin_username: str | None) -> Screen:
    text = block(
        notice("error", "Подписка истекла"),
        detail_lines(
            f"Дата окончания: {b(expired_at if expired_at is not None else '—')}",
            f"План: {b(plan if plan is not None else '—')}",
        ),
        "Продлите подписку, чтобы вернуть доступ к функциям.",
    )
    return Screen(text, renew_markup(admin_username))
