"""Linkul rapid de anulare din reminder: `/bookings/quick-cancel/{token}`.

„Acum” în teste este 7 ianuarie 2030, 09:00. Anularea cere cel puțin 2 ore
înainte de început (ca `POST /bookings/{id}/cancel`).
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.security import create_quick_cancel_token
from app.models import Booking, BookingStatus, Notification, NotificationCategory
from app.services.booking_notices import BookingNotices
from app.services.quick_cancel_service import quick_cancel_token
from tests.conftest import ANDREI, DARIA, make_booking
from tests.test_notifications import note

URL = "/v1/bookings/quick-cancel"


def auth(user: int) -> dict[str, str]:
    from tests.conftest import headers

    return headers(user)


def link(booking: Booking) -> str:
    return f"{URL}/{quick_cancel_token(booking)}"


# ---------- butonul din reminder ----------
def test_reminder_has_the_quick_cancel_action(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 7, 11))
    assert BookingNotices(db).send_due_reminders() == 1

    [item] = client.get("/v1/notifications", headers=auth(ANDREI)).json()["items"]
    assert item["category"] == "reminder"
    action = item["action"]
    assert action["type"] == "quick_cancel"
    assert action["label"] == "Nu mai poți ajunge? Eliberează locul"
    assert action["href"].startswith("/bookings/quick-cancel/")

    # Butonul duce la pasul de confirmare al acestei rezervări.
    response = client.get(f"/v1{action['href']}", headers=auth(ANDREI))
    assert response.status_code == 200
    assert response.json()["booking"]["id"] == booking.id


def test_reminder_too_close_to_start_opens_the_booking_instead(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 7, 10))
    note(db, category=NotificationCategory.REMINDER, booking_id=booking.id)
    [item] = client.get("/v1/notifications", headers=auth(ANDREI)).json()["items"]
    assert item["action"]["type"] == "open_booking"


# ---------- GET: pasul de confirmare ----------
def test_resolve_shows_the_booking_and_that_it_can_be_cancelled(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    response = client.get(link(booking), headers=auth(ANDREI))
    assert response.status_code == 200
    body = response.json()
    assert body["booking"]["id"] == booking.id
    assert body["booking"]["status"] == "confirmed"
    assert body["canCancel"] is True
    assert body["reasonIfNot"] is None


def test_resolve_less_than_two_hours_before(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 7, 10))
    body = client.get(link(booking), headers=auth(ANDREI)).json()
    assert body["canCancel"] is False
    assert body["reasonIfNot"] == "CANCELLATION_WINDOW_EXPIRED"


def test_resolve_cancelled_booking(client, db):
    booking = make_booking(
        db, start=datetime(2030, 1, 8, 10), status=BookingStatus.CANCELLED
    )
    body = client.get(link(booking), headers=auth(ANDREI)).json()
    assert body["canCancel"] is False
    assert body["reasonIfNot"] == "BOOKING_NOT_CANCELLABLE_IN_STATE"


# ---------- POST: anularea ----------
def test_confirm_cancels_the_booking(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    response = client.post(link(booking), headers=auth(ANDREI))
    assert response.status_code == 200
    body = response.json()
    assert body["booking"]["status"] == "cancelled"
    assert body["waitlistNotified"] == 0
    db.expire_all()
    assert db.get(Booking, booking.id).status == BookingStatus.CANCELLED
    # Titularul primește anunțul anulării, ca la anularea obișnuită.
    categories = db.scalars(select(Notification.category)).all()
    assert NotificationCategory.CANCELLATION in categories


def test_confirm_twice_is_409(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    assert client.post(link(booking), headers=auth(ANDREI)).status_code == 200
    response = client.post(link(booking), headers=auth(ANDREI))
    assert response.status_code == 409
    assert response.json()["code"] == "BOOKING_NOT_CANCELLABLE_IN_STATE"


def test_confirm_less_than_two_hours_before_is_422(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 7, 10))
    response = client.post(link(booking), headers=auth(ANDREI))
    assert response.status_code == 422
    assert response.json()["code"] == "CANCELLATION_WINDOW_EXPIRED"


# ---------- securitatea linkului ----------
@pytest.mark.parametrize("method", ["get", "post"])
def test_link_of_another_user_is_404(client, db, method):
    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    response = getattr(client, method)(link(booking), headers=auth(DARIA))
    assert response.status_code == 404
    db.expire_all()
    assert db.get(Booking, booking.id).status == BookingStatus.CONFIRMED


@pytest.mark.parametrize("method", ["get", "post"])
def test_tampered_link_is_404(client, db, method):
    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    response = getattr(client, method)(link(booking)[:-3] + "abc", headers=auth(ANDREI))
    assert response.status_code == 404


def test_link_for_a_missing_booking_is_404(client):
    token = create_quick_cancel_token(
        ANDREI, 999, datetime.now(timezone.utc) + timedelta(days=1)
    )
    assert client.get(f"{URL}/{token}", headers=auth(ANDREI)).status_code == 404


@pytest.mark.parametrize("method", ["get", "post"])
def test_expired_link_is_410(client, db, method):
    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    token = create_quick_cancel_token(
        ANDREI, booking.id, datetime.now(timezone.utc) - timedelta(seconds=5)
    )
    response = getattr(client, method)(f"{URL}/{token}", headers=auth(ANDREI))
    assert response.status_code == 410
    assert response.json()["code"] == "LINK_EXPIRED"


def test_token_expires_at_the_start_of_the_booking(db):
    import jwt

    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    claims = jwt.decode(
        quick_cancel_token(booking), options={"verify_signature": False}
    )
    # 10:00 ora României (+02:00) = 08:00 UTC
    assert claims["exp"] == int(
        datetime(2030, 1, 8, 8, tzinfo=timezone.utc).timestamp()
    )
    assert claims["sub"] == str(ANDREI) and claims["bid"] == booking.id


def test_quick_cancel_token_is_not_an_access_token(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    token = quick_cancel_token(booking)
    response = client.get("/v1/users/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_link_requires_authentication(client, db):
    booking = make_booking(db, start=datetime(2030, 1, 8, 10))
    assert client.get(link(booking)).status_code == 401
    assert client.post(link(booking)).status_code == 401


def test_too_long_token_is_rejected(client):
    assert client.get(f"{URL}/{'a' * 1025}", headers=auth(ANDREI)).status_code == 400
