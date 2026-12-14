from datetime import date, datetime

from bot.ui import admin, client, notify
from bot.ui.core import Appt


def _appointment() -> Appt:
    return Appt(
        id=1,
        start=datetime(2026, 11, 20, 10, 0),
        end=datetime(2026, 11, 20, 11, 0),
        service="Стрижка",
        price=1200,
        staff="Анна",
        client="Иван",
        phone="+79990001122",
        status="scheduled",
        tg_username="ivan_salon",
    )


def test_client_booking_details_are_regular_labeled_lines():
    screen = client.booked(
        service="Стрижка",
        price=1200,
        staff="Анна",
        start=datetime(2026, 11, 20, 10, 0),
        end=datetime(2026, 11, 20, 11, 0),
        today=date(2026, 11, 20),
    )

    assert "<blockquote>" not in screen.text
    assert "Услуга: <b>Стрижка</b>" in screen.text
    assert "Стоимость: <b>1\xa0200\xa0₽</b>" in screen.text
    assert "Мастер: Анна" in screen.text


def test_admin_appointment_card_uses_labeled_details_without_quote_blocks():
    screen = admin.appointment_card(_appointment(), list_source="history", page=0)

    assert "<blockquote>" not in screen.text
    assert "Время: <b>10:00–11:00</b>" in screen.text
    assert "Услуга: Стрижка" in screen.text
    assert "Клиент: Иван" in screen.text
    assert "Телефон: <code>+79990001122</code>" in screen.text
    assert 'Telegram: <a href="https://t.me/ivan_salon">@ivan_salon</a>' in screen.text


def test_admin_broadcast_preview_and_event_notification_have_no_quote_blocks():
    broadcast = admin.broadcast_confirm("Текст рассылки", recipients=3)
    notification = notify.new_appointment_owner(
        {
            "client_name": "Иван",
            "service_name": "Стрижка",
            "staff_name": "Анна",
            "date": "20 ноября",
            "client_phone": "+79990001122",
            "client_tg_username": "ivan_salon",
        },
        "10:00–11:00",
    )

    assert "<blockquote>" not in broadcast.text
    assert "Текст сообщения:" in broadcast.text
    assert "Текст рассылки" in broadcast.text
    assert "<blockquote>" not in notification.text
    assert "Клиент: <b>Иван</b>" in notification.text
    assert "Телефон: <code>+79990001122</code>" in notification.text
    assert "@ivan_salon" in notification.text
    assert "Услуга: Стрижка" in notification.text


def test_rescheduled_appointment_notification_shows_old_and_new_times():
    notification = notify.rescheduled_appointment_owner(
        {
            "client_name": "Иван",
            "client_phone": "+79990001122",
            "client_tg_username": "ivan_salon",
            "service_name": "Стрижка",
            "staff_name": "Анна",
        },
        "24.11.2026 10:00–11:00",
        "25.11.2026 12:00–13:00",
    )

    assert "Клиент перенёс запись" in notification.text
    assert "Было: 24.11.2026 10:00–11:00" in notification.text
    assert "Стало: 25.11.2026 12:00–13:00" in notification.text
    assert "Телефон: <code>+79990001122</code>" in notification.text
    assert "@ivan_salon" in notification.text
