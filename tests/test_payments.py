"""Plata rezervărilor de către utilizatori: prețul, `pending_payment`, plata cu
cardul (procesator simulat), expirarea, chitanța, anularea cu rambursare și
rezervările lunii la preț redus.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
Prețurile din seed sunt 0 în teste; aici Terenul costă 40 lei (redus 15).
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models import (
    AuditEventType,
    AuditLogEntry,
    Booking,
    BookingStatus,
    Facility,
    Notification,
    NotificationCategory,
    NotificationDelivery,
    Payment,
    PaymentStatus,
)
from app.models.enums import CancellationSource
from app.services import notification_worker
from app.services.payment_flow_service import PaymentFlowService
from tests.conftest import (
    ADMIN,
    ANDREI,
    DARIA,
    ELENA,
    FAKE_NOW,
    FITNESS,
    TEREN,
    VLAD,
    headers,
    make_booking,
    slot,
)


@pytest.fixture(autouse=True)
def prices(db):
    """Terenul: 40 lei întreg, 15 lei redus; Sala fitness: 25 / 10."""
    for facility_id, full, reduced in (
        (TEREN, "40.00", "15.00"),
        (FITNESS, "25.00", "10.00"),
    ):
        facility = db.get(Facility, facility_id)
        facility.full_price, facility.reduced_price = Decimal(full), Decimal(reduced)
    db.commit()


@pytest.fixture
def clock(monkeypatch):
    """Mută „acum” pentru plăți (ex. după expirarea celor 15 minute)."""

    def move(delta: timedelta) -> None:
        for module in ("payment_flow_service", "booking_service", "payment_service"):
            monkeypatch.setattr(
                f"app.services.{module}.now_local", lambda: FAKE_NOW + delta
            )

    return move


def book(client, user=ANDREI, facility=TEREN, day=8, hour=10, **extra):
    return client.post(
        "/v1/bookings",
        json={"facilityId": facility, **slot(day, hour), **extra},
        headers=headers(user),
    )


def booked(client, **kwargs) -> dict:
    response = book(client, **kwargs)
    assert response.status_code == 201, response.text
    return response.json()


def pay(client, payment_id, token="tok_visa", user=ANDREI, key=None):
    extra = {"Idempotency-Key": key} if key else {}
    return client.post(
        f"/v1/payments/{payment_id}/confirm",
        json={"paymentMethodToken": token},
        headers={**headers(user), **extra},
    )


def paid(client, **kwargs) -> dict:
    booking = booked(client, **kwargs)
    user = kwargs.get("user", ANDREI)
    response = pay(client, booking["payment"]["id"], user=user)
    assert response.status_code == 200, response.text
    return booking


def quote(client, user=ANDREI, facility=TEREN, day=8, hour=10):
    return client.get(
        "/v1/bookings/price-quote",
        params={"facilityId": facility, "startTime": slot(day, hour)["startTime"]},
        headers=headers(user),
    )


def audit(db, event_type: AuditEventType) -> list[AuditLogEntry]:
    db.expire_all()
    return list(
        db.scalars(select(AuditLogEntry).where(AuditLogEntry.type == event_type))
    )


def payment_row(db, payment_id: int) -> Payment:
    db.expire_all()
    return db.get(Payment, payment_id)


# ---------- prețul ----------


def test_quote_for_a_student(client):
    response = quote(client)
    assert response.status_code == 200
    assert response.json() == {
        "facilityId": TEREN,
        "startTime": "2030-01-08T10:00:00+02:00",
        "priceTier": "reduced",
        "price": {"amount": 15.0, "currency": "RON"},
        "fullPrice": {"amount": 40.0, "currency": "RON"},
        "reducedPrice": {"amount": 15.0, "currency": "RON"},
        "reducedRemaining": 4,
        "paymentTimeoutMinutes": 15,
        "note": "Preț redus · după aceasta mai ai 3 la preț redus în lună.",
    }


@pytest.mark.parametrize(
    ("user", "tier", "amount", "reduced"),
    [
        (ELENA, "reduced", 15.0, 15.0),
        (VLAD, "full", 40.0, None),
        (ADMIN, "full", 40.0, None),
    ],
)
def test_quote_by_role(client, user, tier, amount, reduced):
    data = quote(client, user=user).json()
    assert data["priceTier"] == tier
    assert data["price"]["amount"] == amount
    assert (data["reducedPrice"] or {}).get("amount") == reduced


def test_quote_validation(client):
    assert (
        client.get("/v1/bookings/price-quote", params={"facilityId": TEREN}).status_code
        == 401
    )
    assert quote(client, facility=999).status_code == 404
    response = client.get(
        "/v1/bookings/price-quote",
        params={"facilityId": TEREN, "startTime": "mâine"},
        headers=headers(ANDREI),
    )
    assert response.status_code == 400


# ---------- crearea rezervării ----------


def test_booking_waits_for_payment(client, db):
    data = booked(client)
    assert data["status"] == "pending_payment"
    assert data["priceTier"] == "reduced"
    assert data["price"] == {"amount": 15.0, "currency": "RON"}
    assert data["payment"]["status"] == "pending"
    assert data["paymentDueAt"] == "2030-01-07T09:15:00+02:00"
    assert data["canCancel"] is True
    row = payment_row(db, data["payment"]["id"])
    assert row.amount == Decimal("15.00")
    assert row.expires_at == FAKE_NOW + timedelta(minutes=15)
    # În baza de date rezervarea ține intervalul (confirmată, dar neplătită).
    assert db.get(Booking, data["id"]).status == BookingStatus.CONFIRMED
    [entry] = audit(db, AuditEventType.RESERVATION_CONFIRMED)
    assert "în așteptarea plății (15 minute)" in entry.description


def test_unpaid_booking_holds_the_slot(client):
    booked(client)
    response = book(client, user=DARIA)
    assert response.status_code == 409
    assert response.json()["code"] == "SLOT_ALREADY_BOOKED"


def test_free_facility_is_confirmed_directly(client, db):
    facility = db.get(Facility, TEREN)
    facility.full_price = facility.reduced_price = Decimal(0)
    db.commit()
    data = booked(client)
    assert data["status"] == "confirmed"
    assert data["payment"] is None
    assert data["price"] == {"amount": 0.0, "currency": "RON"}
    assert db.scalar(select(func.count()).select_from(Payment)) == 0


def test_fifth_booking_of_the_month_costs_the_full_price(client):
    tiers = [booked(client, day=8 + i)["priceTier"] for i in range(5)]
    assert tiers == ["reduced"] * 4 + ["full"]
    assert quote(client, day=20).json()["priceTier"] == "full"
    # Luna următoare începe din nou cu preț redus.
    february = client.get(
        "/v1/bookings/price-quote",
        params={"facilityId": TEREN, "startTime": "2030-02-04T10:00:00+02:00"},
        headers=headers(ANDREI),
    ).json()
    assert february["priceTier"] == "reduced"


def test_cancelled_booking_gives_the_reduced_price_back(client):
    first = booked(client, day=8)
    for day in (9, 10, 11):
        booked(client, day=day)
    assert quote(client, day=12).json()["priceTier"] == "full"
    client.post(f"/v1/bookings/{first['id']}/cancel", headers=headers(ANDREI))
    assert quote(client, day=12).json()["priceTier"] == "reduced"


def test_external_users_always_pay_the_full_price(client):
    data = booked(client, user=VLAD)
    assert (data["priceTier"], data["price"]["amount"]) == ("full", 40.0)


def test_expected_price(client, db):
    assert book(client, expectedPrice=15).status_code == 201
    response = book(client, day=9, expectedPrice=12.5)
    assert response.status_code == 409
    problem = response.json()
    assert problem["code"] == "PRICE_CHANGED"
    assert problem["extensions"] == {
        "expectedPrice": 12.5,
        "currentPrice": 15.0,
        "priceTier": "reduced",
    }
    assert db.scalar(select(func.count()).select_from(Booking)) == 1
    assert book(client, day=9, expectedPrice=-1).status_code == 400


def test_concurrent_bookings_get_only_one_last_reduced_price(client):
    for day in (8, 9, 10):
        booked(client, day=day)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda d: booked(client, day=d), (11, 12)))
    assert sorted(r["priceTier"] for r in results) == ["full", "reduced"]


# ---------- plata ----------


def test_successful_payment(client, db):
    data = booked(client)
    response = pay(client, data["payment"]["id"])
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["paidAt"] == "2030-01-07T09:00:00+02:00"
    assert body["card"] == {"brand": "visa", "last4": "4242"}
    assert body["receiptNumber"] == f"CH-2030-{data['payment']['id']:06d}"
    assert body["expiresAt"] is None
    assert response.headers["cache-control"] == "no-store"

    booking = client.get(f"/v1/bookings/{data['id']}", headers=headers(ANDREI)).json()
    assert booking["status"] == "confirmed"
    assert booking["paymentDueAt"] is None
    assert booking["payment"]["status"] == "succeeded"

    [entry] = audit(db, AuditEventType.PAYMENT_SUCCEEDED)
    assert entry.actor_user_id == ANDREI and entry.reference == data["code"]
    notice = db.scalars(
        select(Notification).where(
            Notification.category == NotificationCategory.PAYMENT_RECEIPT
        )
    ).one()
    assert "15,00 lei" in notice.body
    assert db.scalars(select(NotificationDelivery)).one().channel == "email"


@pytest.mark.parametrize(
    ("token", "reason"),
    [
        ("tok_declined", "card_declined"),
        ("tok_insufficient_funds", "insufficient_funds"),
        ("tok_expired_card", "expired_card"),
        ("tok_unknown", "invalid_payment_method"),
    ],
)
def test_declined_card_can_be_retried(client, db, token, reason):
    data = booked(client)
    payment_id = data["payment"]["id"]
    response = pay(client, payment_id, token=token)
    assert response.status_code == 402
    problem = response.json()
    assert problem["code"] == "PAYMENT_DECLINED"
    assert problem["extensions"]["reason"] == reason
    assert problem["extensions"]["attemptsLeft"] == 4
    assert problem["extensions"]["expiresAt"] == "2030-01-07T09:15:00+02:00"
    row = payment_row(db, payment_id)
    assert (row.status, row.failure_code, row.attempts) == (
        PaymentStatus.FAILED,
        reason,
        1,
    )
    assert len(audit(db, AuditEventType.PAYMENT_FAILED)) == 1
    # Rezervarea rămâne în așteptarea plății; alt card reușește.
    booking = client.get(f"/v1/bookings/{data['id']}", headers=headers(ANDREI)).json()
    assert booking["status"] == "pending_payment"
    assert pay(client, payment_id).json()["status"] == "succeeded"
    assert payment_row(db, payment_id).failure_code is None


def test_too_many_attempts(client):
    payment_id = booked(client)["payment"]["id"]
    for _ in range(5):
        assert pay(client, payment_id, token="tok_declined").status_code == 402
    response = pay(client, payment_id)
    assert response.status_code == 429
    assert response.json()["code"] == "PAYMENT_ATTEMPTS_EXCEEDED"


def test_paying_twice(client, db):
    payment_id = booked(client)["payment"]["id"]
    assert pay(client, payment_id, key="k-1").status_code == 200
    again = pay(client, payment_id)
    assert again.status_code == 409
    assert again.json()["code"] == "PAYMENT_ALREADY_COMPLETED"
    # Aceeași cerere retrimisă (același Idempotency-Key): aceeași plată, fără o a
    # doua încasare.
    same = pay(client, payment_id, key="k-1")
    assert same.status_code == 200
    assert same.json()["status"] == "succeeded"
    assert len(audit(db, AuditEventType.PAYMENT_SUCCEEDED)) == 1


def test_simultaneous_payments_charge_once(client, db, monkeypatch):
    payment_id = booked(client)["payment"]["id"]
    charges = []

    class SlowProcessor:
        def charge(self, token, amount):
            time.sleep(0.3)
            charges.append(amount)
            from app.services.payment_processor import Charge

            return Charge("visa", "4242")

    monkeypatch.setattr(
        "app.services.payment_flow_service.get_processor", SlowProcessor
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(
            pool.map(lambda _: pay(client, payment_id).status_code, range(2))
        )
    assert codes == [200, 409]
    assert len(charges) == 1


def test_other_peoples_payments_are_invisible(client):
    payment_id = booked(client)["payment"]["id"]
    assert (
        client.get(f"/v1/payments/{payment_id}", headers=headers(DARIA)).status_code
        == 404
    )
    assert pay(client, payment_id, user=DARIA).status_code == 404
    assert (
        client.get(
            f"/v1/payments/{payment_id}/receipt", headers=headers(DARIA)
        ).status_code
        == 404
    )
    assert client.get(f"/v1/payments/{payment_id}").status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"paymentMethodToken": "ab"},
        {"paymentMethodToken": "tok visa"},
        {"paymentMethodToken": "x" * 201},
        {"paymentMethodToken": "tok_visa", "cardNumber": "4242424242424242"},
    ],
)
def test_invalid_payment_body(client, db, body):
    payment_id = booked(client)["payment"]["id"]
    response = client.post(
        f"/v1/payments/{payment_id}/confirm", json=body, headers=headers(ANDREI)
    )
    assert response.status_code == 400
    assert payment_row(db, payment_id).attempts == 0


# ---------- expirarea ----------


def test_payment_after_the_deadline_is_refused(client, db, clock):
    data = booked(client)
    clock(timedelta(minutes=16))
    response = pay(client, data["payment"]["id"])
    assert response.status_code == 409
    assert response.json()["code"] == "PAYMENT_EXPIRED"
    db.expire_all()
    booking = db.get(Booking, data["id"])
    assert booking.status == BookingStatus.CANCELLED
    assert booking.cancelled_by == CancellationSource.SYSTEM
    assert payment_row(db, data["payment"]["id"]).status == PaymentStatus.EXPIRED


def test_unpaid_bookings_expire_and_free_the_slot(client, db, clock):
    data = booked(client)
    paid(client, day=9)
    clock(timedelta(minutes=14))
    assert PaymentFlowService(db).expire_due() == 0
    clock(timedelta(minutes=15))
    assert PaymentFlowService(db).expire_due() == 1
    db.expire_all()
    assert db.get(Booking, data["id"]).status == BookingStatus.CANCELLED
    notice = db.scalars(
        select(Notification).where(
            Notification.category == NotificationCategory.PAYMENT_EXPIRED
        )
    ).one()
    assert notice.user_id == ANDREI
    [entry] = audit(db, AuditEventType.BOOKING_CANCELLED)
    assert entry.actor_user_id is None
    # Intervalul e liber pentru altcineva; rezervarea plătită rămâne.
    assert book(client, user=DARIA).status_code == 201
    assert PaymentFlowService(db).expire_due() == 0


def test_worker_expires_unpaid_bookings(client, db, clock):
    data = booked(client)
    clock(timedelta(minutes=20))
    notification_worker.run_once()
    db.expire_all()
    assert db.get(Booking, data["id"]).status == BookingStatus.CANCELLED


# ---------- anularea ----------


def test_unpaid_booking_can_be_cancelled_any_time(client, db):
    data = booked(client, day=7, hour=10)  # peste o oră: sub cele 2 ore
    response = client.post(f"/v1/bookings/{data['id']}/cancel", headers=headers(ANDREI))
    assert response.status_code == 200
    assert response.json()["refund"] is None
    assert payment_row(db, data["payment"]["id"]).status == PaymentStatus.CANCELLED


def test_cancelling_a_paid_booking_refunds_it(client, db):
    data = paid(client)
    response = client.post(
        f"/v1/bookings/{data['id']}/cancel",
        json={"reason": "Nu mai pot ajunge."},
        headers=headers(ANDREI),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["refund"]["amount"] == {"amount": 15.0, "currency": "RON"}
    assert body["refund"]["initiatedBy"] == "user"
    assert body["quotaRestored"] is True
    assert body["booking"]["payment"]["status"] == "refunded"
    assert payment_row(db, data["payment"]["id"]).status == PaymentStatus.REFUNDED


def test_paid_booking_follows_the_two_hour_rule(client, db):
    data = paid(client, day=7, hour=10)
    response = client.post(f"/v1/bookings/{data['id']}/cancel", headers=headers(ANDREI))
    assert response.status_code == 422
    assert payment_row(db, data["payment"]["id"]).status == PaymentStatus.SUCCEEDED


# ---------- plățile mele și chitanța ----------


def test_my_payments(client):
    first = paid(client)
    second = booked(client, day=9)
    booked(client, user=DARIA, day=10)
    data = client.get("/v1/payments", headers=headers(ANDREI)).json()
    assert [p["id"] for p in data["items"]] == [
        second["payment"]["id"],
        first["payment"]["id"],
    ]
    assert data["totalItems"] == 2
    pending = client.get(
        "/v1/payments", params={"status": "pending"}, headers=headers(ANDREI)
    ).json()
    assert [p["id"] for p in pending["items"]] == [second["payment"]["id"]]
    detail = client.get(
        f"/v1/payments/{first['payment']['id']}", headers=headers(ANDREI)
    ).json()
    assert detail["bookingCode"] == first["code"]


def test_receipt(client, db):
    data = paid(client)
    response = client.get(
        f"/v1/payments/{data['payment']['id']}/receipt", headers=headers(ANDREI)
    )
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")
    assert "chitanta-CH-2030-" in response.headers["content-disposition"]
    unpaid = booked(client, day=9)
    response = client.get(
        f"/v1/payments/{unpaid['payment']['id']}/receipt", headers=headers(ANDREI)
    )
    assert response.status_code == 409
    assert response.json()["code"] == "PAYMENT_NOT_COMPLETED"


# ---------- rezervările lunii la preț redus ----------


def test_my_quota(client):
    booked(client)
    data = client.get("/v1/users/me/quota", headers=headers(ANDREI)).json()
    assert data == {
        "month": "2030-01",
        "included": 4,
        "used": 1,
        "remaining": 3,
        "resetsOn": "2030-02-01",
        "priority": False,
        "limitReached": False,
        "nextPriceTier": "reduced",
        "appliesTo": "student",
    }
    february = client.get(
        "/v1/users/me/quota", params={"month": "2030-02"}, headers=headers(ANDREI)
    ).json()
    assert february["used"] == 0
    external = client.get("/v1/users/me/quota", headers=headers(VLAD)).json()
    assert (external["included"], external["nextPriceTier"]) == (None, "full")
    assert client.get("/v1/users/me/quota", headers=headers(ADMIN)).status_code == 404
    bad = client.get(
        "/v1/users/me/quota", params={"month": "2030-13"}, headers=headers(ANDREI)
    )
    assert bad.status_code == 400


# ---------- lista de așteptare ----------


def test_waitlist_offer_creates_a_payable_booking(client, db):
    taken = paid(client, user=DARIA)
    joined = client.post(
        "/v1/waitlist",
        json={"facilityId": TEREN, **slot(8, 10)},
        headers=headers(ANDREI),
    )
    assert joined.status_code == 201, joined.text
    client.post(f"/v1/bookings/{taken['id']}/cancel", headers=headers(DARIA))
    response = client.post(
        f"/v1/waitlist/{joined.json()['id']}/accept", headers=headers(ANDREI)
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "pending_payment"
    assert data["price"]["amount"] == 15.0


def test_moving_a_booking_keeps_its_payment(client, db):
    original = paid(client, hour=12)
    blocker = make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 10))
    joined = client.post(
        "/v1/waitlist",
        json={"facilityId": TEREN, **slot(8, 10), "replaceBookingId": original["id"]},
        headers=headers(ANDREI),
    )
    assert joined.status_code == 201, joined.text
    client.post(f"/v1/bookings/{blocker.id}/cancel", headers=headers(DARIA))
    response = client.post(
        f"/v1/waitlist/{joined.json()['id']}/accept", headers=headers(ANDREI)
    )
    assert response.status_code == 200, response.text
    moved = response.json()
    assert moved["status"] == "confirmed"
    assert moved["payment"]["id"] == original["payment"]["id"]
    assert (moved["priceTier"], moved["price"]["amount"]) == ("reduced", 15.0)
    assert payment_row(db, original["payment"]["id"]).booking_id == moved["id"]
    assert db.scalar(select(func.count()).select_from(Payment)) == 1
