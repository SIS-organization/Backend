"""KAN-40: eliberarea anticipată (`POST /bookings/{id}/release-early`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest); unele teste
mută ceasul la 09:20. Rezervarea în desfășurare este 09:00–10:00.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models import (
    AuditEventType,
    AuditLogEntry,
    Booking,
    BookingStatus,
    Notification,
    NotificationCategory,
    Payment,
    PaymentStatus,
    PriceTier,
)
from tests.conftest import (
    ADMIN,
    ANDREI,
    BAZIN,
    DARIA,
    ELENA,
    FAKE_NOW,
    TEREN,
    headers,
    make_booking,
)

NOW_0920 = FAKE_NOW + timedelta(minutes=20)


@pytest.fixture
def at_0920(monkeypatch):
    """Ceasul la 09:20 (în timpul rezervării 09:00–10:00)."""
    monkeypatch.setattr("app.services.booking_service.now_local", lambda: NOW_0920)


def at(hour: int, minute: int = 0, day: int = 7) -> str:
    return f"2030-01-{day:02d}T{hour:02d}:{minute:02d}:00+02:00"


HALF_PAST_NINE = "2030-01-07T09:30:00+02:00"


def release(client, booking_id, moment=HALF_PAST_NINE, user=ANDREI, **extra):
    return client.post(
        f"/v1/bookings/{booking_id}/release-early",
        json={"releaseFrom": moment, **extra},
        headers=headers(user),
    )


def running(db, user=ANDREI, facility=TEREN) -> Booking:
    """Rezervarea de azi 09:00–10:00, în desfășurare."""
    return make_booking(db, user, facility, datetime(2030, 1, 7, 9))


def notices(db) -> list[Notification]:
    db.expire_all()
    return list(
        db.scalars(
            select(Notification).where(
                Notification.category == NotificationCategory.REMINDER
            )
        )
    )


def test_release_the_rest_of_the_hour(client, db, at_0920):
    booking = running(db)
    response = release(client, booking.id)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["earlyReleasedAt"] == "2030-01-07T09:30:00+02:00"
    assert data["canReleaseEarly"] is False
    assert data["status"] == "confirmed"  # nu se anulează
    db.expire_all()
    assert db.get(Booking, booking.id).status == BookingStatus.CONFIRMED

    [entry] = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.BOOKING_RELEASED_EARLY
        )
    ).all()
    assert entry.actor_user_id == ANDREI
    assert entry.description == "Teren · liber de la 09:30 până la 10:00 (30 min)"
    assert entry.result == "0 persoane anunțate"


def test_next_booking_holder_may_start_earlier(client, db, at_0920):
    booking = running(db)
    later = make_booking(db, DARIA, TEREN, datetime(2030, 1, 7, 10))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 7, 11))  # nu începe imediat
    response = release(client, booking.id)
    assert response.status_code == 200
    [notice] = notices(db)
    assert notice.user_id == DARIA
    assert notice.booking_id == later.id
    assert notice.title == "Poți începe antrenamentul mai devreme."
    assert "de la 09:30" in notice.body
    entry = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.BOOKING_RELEASED_EARLY
        )
    ).one()
    assert entry.result == "1 persoană anunțată"


def test_every_lane_holder_is_told(client, db, at_0920):
    booking = running(db, facility=BAZIN)
    make_booking(db, DARIA, BAZIN, datetime(2030, 1, 7, 10))
    make_booking(db, ELENA, BAZIN, datetime(2030, 1, 7, 10))
    make_booking(db, ANDREI, BAZIN, datetime(2030, 1, 7, 10))  # tot el: nu
    assert release(client, booking.id).status_code == 200
    assert {n.user_id for n in notices(db)} == {DARIA, ELENA}


def test_release_can_start_now(client, db, at_0920):
    booking = running(db)
    response = release(client, booking.id, moment=at(9, 20))
    assert response.json()["earlyReleasedAt"] == "2030-01-07T09:20:00+02:00"


def test_seconds_are_dropped(client, db, at_0920):
    booking = running(db)
    data = release(client, booking.id, moment="2030-01-07T09:45:37+02:00").json()
    assert data["earlyReleasedAt"] == "2030-01-07T09:45:00+02:00"


@pytest.mark.parametrize(
    "moment",
    [
        at(9, 10),  # înainte de acum (09:20)
        at(10, 0),  # chiar sfârșitul: nu mai rămâne nimic de eliberat
        at(10, 30),  # după sfârșit
        at(9, 30, day=8),
    ],
)
def test_release_time_must_be_inside_the_rest(client, db, at_0920, moment):
    booking = running(db)
    response = release(client, booking.id, moment=moment)
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TIME_RANGE"
    db.expire_all()
    assert db.get(Booking, booking.id).early_released_at is None


def test_only_during_the_booking(client, db):
    later = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 7, 11))
    response = release(client, later.id, moment=at(11, 30))
    assert response.status_code == 422
    assert response.json()["code"] == "BOOKING_NOT_IN_PROGRESS"
    finished = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 7, 7))
    response = release(client, finished.id, moment=at(7, 30))
    assert response.status_code == 422


def test_only_once(client, db, at_0920):
    booking = running(db)
    assert release(client, booking.id).status_code == 200
    again = release(client, booking.id, moment=at(9, 40))
    assert again.status_code == 409
    assert again.json()["code"] == "BOOKING_ALREADY_RELEASED"


def test_cancelled_booking_cannot_be_released(client, db, at_0920):
    booking = make_booking(
        db, ANDREI, TEREN, datetime(2030, 1, 7, 9), BookingStatus.CANCELLED
    )
    response = release(client, booking.id)
    assert response.status_code == 409
    assert response.json()["code"] == "BOOKING_NOT_ACTIVE"


def test_unpaid_booking_cannot_be_released(client, db, at_0920):
    booking = running(db)
    db.add(
        Payment(
            booking_id=booking.id,
            user_id=ANDREI,
            amount=Decimal("15.00"),
            price_tier=PriceTier.REDUCED,
            status=PaymentStatus.PENDING,
            expires_at=NOW_0920 + timedelta(minutes=5),
        )
    )
    db.commit()
    response = release(client, booking.id)
    assert response.status_code == 409
    assert response.json()["code"] == "BOOKING_NOT_PAID"


def test_paid_booking_is_not_refunded(client, db, at_0920):
    booking = running(db)
    payment = Payment(
        booking_id=booking.id,
        user_id=ANDREI,
        amount=Decimal("15.00"),
        price_tier=PriceTier.REDUCED,
        status=PaymentStatus.SUCCEEDED,
        paid_at=FAKE_NOW - timedelta(days=1),
    )
    db.add(payment)
    db.commit()
    assert release(client, booking.id).status_code == 200
    db.expire_all()
    assert db.get(Payment, payment.id).status == PaymentStatus.SUCCEEDED


def test_access(client, db, at_0920):
    booking = running(db)
    assert release(client, booking.id, user=DARIA).status_code == 403
    assert release(client, 999).status_code == 404
    response = client.post(
        f"/v1/bookings/{booking.id}/release-early", json={"releaseFrom": at(9, 30)}
    )
    assert response.status_code == 401
    # Administratorul poate elibera rezervarea altcuiva.
    assert release(client, booking.id, user=ADMIN).status_code == 200


@pytest.mark.parametrize(
    "body",
    [{}, {"releaseFrom": "azi"}, {"releaseFrom": at(9, 30), "refund": True}],
)
def test_invalid_body(client, db, at_0920, body):
    booking = running(db)
    response = client.post(
        f"/v1/bookings/{booking.id}/release-early", json=body, headers=headers(ANDREI)
    )
    assert response.status_code == 400


def test_can_release_early_flag(client, db, at_0920):
    booking = running(db)
    later = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 7, 11))
    items = {
        b["id"]: b["canReleaseEarly"]
        for b in client.get("/v1/bookings", headers=headers(ANDREI)).json()["items"]
    }
    assert items == {booking.id: True, later.id: False}
