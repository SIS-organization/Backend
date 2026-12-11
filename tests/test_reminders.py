"""KAN-51: job-ul programat care trimite reminderul înainte de rezervare.

Job-ul este o rundă a procesului din fundal (`notification_worker.run_once`):
la fiecare rundă caută rezervările care încep în următoarele
`REMINDER_LEAD_MINUTES` (implicit 120) și pune reminderul în coadă, apoi
livrările din aceeași rundă îl trimit pe e-mail. Aici „ceasul” este mutat de la
o rundă la alta, ca să verificăm că reminderul pleacă exact la momentul stabilit:
nici mai devreme, nici o rundă mai târziu, și o singură dată.

Regulile de selecție (neplătite, eliberate, făcute în fereastră etc.) sunt
testate în `test_booking_emails.py`.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import (
    Booking,
    DeliveryStatus,
    Notification,
    NotificationCategory,
    NotificationDelivery,
)
from app.services import notification_worker
from app.services.booking_notices import BookingNotices
from tests.conftest import ANDREI, DARIA, FITNESS, make_booking

START = datetime(2030, 1, 7, 12)  # rezervarea începe la 12:00
DUE = START - timedelta(hours=2)  # reminderul trebuie să plece la 10:00


@pytest.fixture
def clock(monkeypatch):
    """Mută „ceasul” job-ului: `clock(datetime)` setează ora rundei următoare."""

    def set_time(moment: datetime) -> None:
        for module in (
            "app.services.booking_notices",
            "app.services.notification_delivery_service",
            "app.services.payment_flow_service",
        ):
            monkeypatch.setattr(f"{module}.now_local", lambda m=moment: m)

    return set_time


def reminders(db) -> list[Notification]:
    db.expire_all()
    return list(
        db.scalars(
            select(Notification)
            .where(Notification.category == NotificationCategory.REMINDER)
            .order_by(Notification.id)
        )
    )


def deliveries(db) -> list[NotificationDelivery]:
    db.expire_all()
    return list(db.scalars(select(NotificationDelivery)))


def test_reminder_leaves_exactly_at_the_scheduled_time(db, clock):
    booking = make_booking(db, user_id=ANDREI, start=START)

    # 09:59:45 – cu o rundă (15 s) înainte de momentul stabilit: încă nimic.
    clock(DUE - timedelta(seconds=15))
    notification_worker.run_once()
    assert reminders(db) == []

    # 10:00 – momentul stabilit: reminderul se creează ȘI pleacă în aceeași rundă.
    clock(DUE)
    assert notification_worker.run_once() == 1
    [reminder] = reminders(db)
    assert reminder.booking_id == booking.id
    [delivery] = deliveries(db)
    assert delivery.channel == "email"
    assert delivery.status == DeliveryStatus.SENT
    assert delivery.sent_at == DUE
    assert db.get(Booking, booking.id).reminder_sent_at == DUE


def test_reminder_is_not_repeated_in_later_rounds(db, clock):
    make_booking(db, user_id=ANDREI, start=START)
    for minute in (0, 1, 30, 90, 119):
        clock(DUE + timedelta(minutes=minute))
        notification_worker.run_once()
    assert len(reminders(db)) == 1
    assert len(deliveries(db)) == 1


def test_late_start_of_the_job_still_sends_before_the_booking(db, clock):
    """Aplicația a fost oprită la 10:00 și pornește la 11:40: reminderul pleacă
    la prima rundă, pentru că rezervarea încă nu a început."""
    make_booking(db, user_id=ANDREI, start=START)
    clock(START - timedelta(minutes=20))
    notification_worker.run_once()
    assert len(reminders(db)) == 1


def test_no_reminder_once_the_booking_has_started(db, clock):
    make_booking(db, user_id=ANDREI, start=START)
    clock(START)
    notification_worker.run_once()
    assert reminders(db) == []


def test_each_booking_gets_its_own_time(db, clock):
    first = make_booking(db, user_id=ANDREI, start=START)
    second = make_booking(
        db, user_id=DARIA, facility_id=FITNESS, start=START.replace(hour=14)
    )

    clock(DUE)
    notification_worker.run_once()
    assert [r.booking_id for r in reminders(db)] == [first.id]

    clock(DUE.replace(hour=12))  # 14:00 minus 2 ore
    notification_worker.run_once()
    assert [r.booking_id for r in reminders(db)] == [first.id, second.id]


def test_lead_time_is_configurable(db, clock, monkeypatch):
    settings = get_settings().model_copy(update={"reminder_lead_minutes": 30})
    monkeypatch.setattr("app.services.booking_notices.get_settings", lambda: settings)
    make_booking(db, user_id=ANDREI, start=START)

    clock(START - timedelta(minutes=31))
    notification_worker.run_once()
    assert reminders(db) == []

    clock(START - timedelta(minutes=30))
    notification_worker.run_once()
    assert len(reminders(db)) == 1


def test_a_failing_step_does_not_stop_the_reminders(db, clock, monkeypatch):
    """Dacă anularea plăților expirate eșuează, reminderele și livrările din
    aceeași rundă rulează totuși."""

    def broken(self, limit=100):
        raise RuntimeError("eroare simulată")

    monkeypatch.setattr(
        "app.services.payment_flow_service.PaymentFlowService.expire_due", broken
    )
    make_booking(db, user_id=ANDREI, start=START)
    clock(DUE)
    assert notification_worker.run_once() == 1
    assert len(reminders(db)) == 1


def test_one_broken_booking_does_not_block_the_others(db, clock, monkeypatch):
    broken = make_booking(db, user_id=ANDREI, start=START)
    ok = make_booking(db, user_id=DARIA, facility_id=FITNESS, start=START)
    original = BookingNotices._remind

    def remind(self, booking, now):
        if booking.id == broken.id:
            raise RuntimeError("eroare simulată")
        original(self, booking, now)

    monkeypatch.setattr(BookingNotices, "_remind", remind)
    clock(DUE)
    notification_worker.run_once()
    assert [r.booking_id for r in reminders(db)] == [ok.id]
    assert db.get(Booking, broken.id).reminder_sent_at is None  # reîncercat

    # Problema a dispărut: runda următoare îl trimite și pe al doilea.
    monkeypatch.setattr(BookingNotices, "_remind", original)
    clock(DUE + timedelta(seconds=15))
    notification_worker.run_once()
    assert sorted(r.booking_id for r in reminders(db)) == sorted([ok.id, broken.id])
