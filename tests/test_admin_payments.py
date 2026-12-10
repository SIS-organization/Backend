"""Plățile văzute de administrator: `/admin/payments`, rambursări, prețurile
facilităților, încasările din raport și rambursările la anulări.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest). Plățile
sunt inserate direct (fluxul de plată al utilizatorului vine separat).
"""

import io
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal

import pytest
from openpyxl import load_workbook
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
    PriceTier,
    Refund,
)
from app.models.enums import CancellationSource
from tests.conftest import (
    ADMIN,
    ANDREI,
    DARIA,
    FITNESS,
    SALA,
    TEREN,
    VLAD,
    headers,
    make_booking,
)

URL = "/v1/admin/payments"
PAID_AT = datetime(2030, 1, 5, 12, 0)


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def make_payment(
    db,
    booking: Booking,
    status: PaymentStatus = PaymentStatus.SUCCEEDED,
    amount: str = "15.00",
    tier: PriceTier = PriceTier.REDUCED,
    created_at: datetime = datetime(2030, 1, 5, 11, 50),
    receipt: str | None = "auto",
) -> Payment:
    """O plată inserată direct (plătită implicit, cu chitanță și card); rezervarea
    primește același tarif și preț."""
    paid = status in (PaymentStatus.SUCCEEDED, PaymentStatus.REFUNDED)
    booking.price_tier = tier
    booking.price = Decimal(amount)
    payment = Payment(
        booking_id=booking.id,
        user_id=booking.user_id,
        amount=Decimal(amount),
        price_tier=tier,
        status=status,
        card_brand="visa" if paid else None,
        card_last4="4242" if paid else None,
        attempts=1,
        paid_at=PAID_AT if paid else None,
        refunded_amount=Decimal(amount)
        if status == PaymentStatus.REFUNDED
        else Decimal(0),
        receipt_number=(f"CH-2030-{booking.id:06d}" if receipt == "auto" else receipt)
        if paid
        else None,
        created_at=created_at,
    )
    db.add(payment)
    db.commit()
    return payment


def paid_booking(db, user=ANDREI, facility=TEREN, day=8, hour=10, **payment) -> Payment:
    booking = make_booking(db, user, facility, datetime(2030, 1, day, hour))
    return make_payment(db, booking, **payment)


def get(client, path="", user=ADMIN, **params):
    return client.get(f"{URL}{path}", params=params, headers=headers(user))


def listing(client, **params) -> dict:
    response = get(client, **params)
    assert response.status_code == 200, response.text
    return response.json()


def refund(
    client, payment_id, reason="Reclamație: nocturna nu a funcționat.", user=ADMIN
):
    return client.post(
        f"{URL}/{payment_id}/refund", json={"reason": reason}, headers=headers(user)
    )


def audit(db, event_type: AuditEventType) -> list[AuditLogEntry]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditLogEntry)
            .where(AuditLogEntry.type == event_type)
            .order_by(AuditLogEntry.id)
        )
    )


def fresh(db, payment: Payment) -> Payment:
    db.expire_all()
    return db.get(Payment, payment.id)


# ---------- acces ----------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", ""),
        ("get", "/1"),
        ("get", "/export?from=2030-01-01&to=2030-01-31&format=csv"),
        ("post", "/1/refund"),
    ],
)
def test_only_administrators(client, method, path):
    call = getattr(client, method)
    kwargs = {"json": {"reason": "Motiv valid"}} if method == "post" else {}
    assert call(f"{URL}{path}", **kwargs).status_code == 401
    for user in (ANDREI, VLAD):
        assert call(f"{URL}{path}", headers=headers(user), **kwargs).status_code == 403


# ---------- lista ----------


def test_list_shape_and_totals(client, db):
    payment = paid_booking(db)
    data = listing(client)
    assert data["totalItems"] == 1
    [item] = data["items"]
    assert set(item) == {
        "id",
        "bookingId",
        "bookingCode",
        "facility",
        "slot",
        "user",
        "priceTier",
        "amount",
        "status",
        "method",
        "card",
        "failureCode",
        "failureMessage",
        "attempts",
        "expiresAt",
        "paidAt",
        "refundedAmount",
        "refunds",
        "receiptNumber",
        "createdAt",
    }
    assert item["id"] == payment.id
    assert item["bookingCode"] == f"USV-0108-{payment.booking_id}"
    assert item["facility"] == {"id": TEREN, "name": "Teren"}
    assert item["slot"] == {
        "startTime": "2030-01-08T10:00:00+02:00",
        "endTime": "2030-01-08T11:00:00+02:00",
    }
    assert item["user"] == {"id": ANDREI, "name": "Andrei Munteanu", "role": "student"}
    assert item["amount"] == {"amount": 15.0, "currency": "RON"}
    assert item["priceTier"] == "reduced"
    assert item["status"] == "succeeded"
    assert item["card"] == {"brand": "visa", "last4": "4242"}
    assert item["paidAt"] == "2030-01-05T12:00:00+02:00"
    assert item["refundedAmount"] is None
    assert item["refunds"] == []
    assert data["totals"] == {
        "collected": {"amount": 15.0, "currency": "RON"},
        "refunded": {"amount": 0.0, "currency": "RON"},
        "net": {"amount": 15.0, "currency": "RON"},
    }


def test_list_is_newest_first_and_paged(client, db):
    ids = [
        paid_booking(db, hour=10 + i, created_at=datetime(2030, 1, 5, 10 + i)).id
        for i in range(3)
    ]
    data = listing(client, page=1, pageSize=2)
    assert [i["id"] for i in data["items"]] == [ids[2], ids[1]]
    assert data["totalPages"] == 2
    assert [i["id"] for i in listing(client, page=2, pageSize=2)["items"]] == [ids[0]]


def test_totals_cover_all_pages_and_refunds(client, db):
    paid_booking(db, hour=10, amount="40.00", tier=PriceTier.FULL)
    paid_booking(db, hour=11, amount="15.00", status=PaymentStatus.REFUNDED)
    paid_booking(db, hour=12, amount="15.00", status=PaymentStatus.PENDING)
    totals = listing(client, pageSize=1)["totals"]
    assert totals["collected"]["amount"] == 55.0
    assert totals["refunded"]["amount"] == 15.0
    assert totals["net"]["amount"] == 40.0


def test_filters(client, db):
    a = paid_booking(db, ANDREI, TEREN, hour=10, created_at=datetime(2030, 1, 3, 9))
    b = paid_booking(
        db,
        DARIA,
        FITNESS,
        hour=11,
        status=PaymentStatus.REFUNDED,
        created_at=datetime(2030, 1, 5, 9),
    )

    def ids(**params):
        return [i["id"] for i in listing(client, **params)["items"]]

    assert ids(status="refunded") == [b.id]
    assert ids(facilityId=TEREN) == [a.id]
    assert ids(userId=DARIA) == [b.id]
    assert ids(**{"from": "2030-01-04"}) == [b.id]
    assert ids(to="2030-01-03") == [a.id]
    assert ids(**{"from": "2030-01-03", "to": "2030-01-05"}) == [b.id, a.id]


@pytest.mark.parametrize(
    ("q", "who"),
    [("munteanu", "a"), ("DARIA", "b"), ("ştan", "b"), ("CH-2030", "both")],
)
def test_search_by_name_and_receipt(client, db, q, who):
    a = paid_booking(db, ANDREI, hour=10)
    b = paid_booking(db, DARIA, hour=11)
    expected = {"a": {a.id}, "b": {b.id}, "both": {a.id, b.id}}[who]
    assert {i["id"] for i in listing(client, q=q)["items"]} == expected


def test_search_by_booking_code_and_special_characters(client, db):
    a = paid_booking(db, hour=10)
    paid_booking(db, DARIA, hour=11)
    code = f"USV-0108-{a.booking_id}"
    assert [i["id"] for i in listing(client, q=code)["items"]] == [a.id]
    assert listing(client, q="%")["items"] == []
    assert listing(client, q="_")["items"] == []


@pytest.mark.parametrize(
    "params",
    [
        {"status": "paid"},
        {"pageSize": 101},
        {"page": 0},
        {"facilityId": 0},
        {"userId": "x"},
        {"from": "2030-01-05", "to": "2030-01-01"},
        {"q": "x" * 101},
    ],
)
def test_invalid_filters(client, params):
    response = get(client, **params)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_list_is_not_cached(client, db):
    paid_booking(db)
    assert get(client).headers["cache-control"] == "no-store"


# ---------- detaliile ----------


def test_details_with_history(client, db):
    payment = paid_booking(db)
    assert refund(client, payment.id).status_code == 200
    response = get(client, f"/{payment.id}")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "refunded"
    assert [e["type"] for e in data["history"]] == ["payment_refunded"]
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("payment_id", "status"), [("999", 404), ("0", 400), ("x", 400), ("9" * 12, 400)]
)
def test_details_of_unknown_or_invalid_payment(client, payment_id, status):
    assert get(client, f"/{payment_id}").status_code == status


# ---------- rambursarea manuală ----------


def test_refund_is_full_logged_and_announced(client, db):
    payment = paid_booking(db)
    response = refund(client, payment.id)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "refunded"
    assert data["refundedAmount"] == {"amount": 15.0, "currency": "RON"}
    [item] = data["refunds"]
    assert item["amount"] == {"amount": 15.0, "currency": "RON"}
    assert item["initiatedBy"] == "administrator"
    assert item["status"] == "succeeded"
    assert item["reason"] == "Reclamație: nocturna nu a funcționat."
    assert item["completedAt"] == "2030-01-07T09:00:00+02:00"

    [entry] = audit(db, AuditEventType.PAYMENT_REFUNDED)
    assert entry.actor_user_id == ADMIN
    assert entry.target_user_id == ANDREI
    assert entry.facility_id == TEREN
    assert entry.reference == f"USV-0108-{payment.booking_id}"
    assert "15,00 lei" in entry.description

    notice = db.scalars(
        select(Notification).where(
            Notification.category == NotificationCategory.PAYMENT_REFUND
        )
    ).one()
    assert notice.user_id == ANDREI
    assert "15,00 lei" in notice.body
    delivery = db.scalars(select(NotificationDelivery)).one()
    assert delivery.channel == "email"
    # Rezervarea rămâne valabilă.
    assert db.get(Booking, payment.booking_id).status == BookingStatus.CONFIRMED


@pytest.mark.parametrize(
    "status",
    [
        PaymentStatus.PENDING,
        PaymentStatus.FAILED,
        PaymentStatus.EXPIRED,
        PaymentStatus.CANCELLED,
        PaymentStatus.REFUNDED,
    ],
)
def test_only_collected_payments_can_be_refunded(client, db, status):
    payment = paid_booking(db, status=status)
    response = refund(client, payment.id)
    assert response.status_code == 409
    assert response.json()["code"] == "PAYMENT_NOT_REFUNDABLE"
    assert audit(db, AuditEventType.PAYMENT_REFUNDED) == []


def test_second_refund_is_refused(client, db):
    payment = paid_booking(db)
    assert refund(client, payment.id).status_code == 200
    assert refund(client, payment.id).status_code == 409
    assert db.scalar(select(func.count()).select_from(Refund)) == 1


@pytest.mark.parametrize(
    "payload",
    [{}, {"reason": "ab"}, {"reason": "x" * 301}, {"reason": "Motiv bun", "amount": 5}],
)
def test_refund_needs_a_valid_reason(client, db, payload):
    payment = paid_booking(db)
    response = client.post(
        f"{URL}/{payment.id}/refund", json=payload, headers=headers(ADMIN)
    )
    assert response.status_code == 400
    assert fresh(db, payment).status == PaymentStatus.SUCCEEDED


def test_refund_of_unknown_payment(client):
    assert refund(client, 999).status_code == 404


def test_simultaneous_refunds_refund_once(client, db, monkeypatch):
    payment = paid_booking(db)
    from app.services import payment_service

    original = payment_service.PaymentService._refund

    def slow_refund(self, *args, **kwargs):
        time.sleep(0.3)  # cât timp prima cerere ține plata blocată
        return original(self, *args, **kwargs)

    monkeypatch.setattr(payment_service.PaymentService, "_refund", slow_refund)
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(
            pool.map(lambda _: refund(client, payment.id).status_code, range(2))
        )
    assert codes == [200, 409]
    assert db.scalar(select(func.count()).select_from(Refund)) == 1


# ---------- exportul ----------


def export(client, **params):
    base = {"from": "2030-01-01", "to": "2030-01-31", "format": "csv"}
    return client.get(
        f"{URL}/export", params={**base, **params}, headers=headers(ADMIN)
    )


def test_export_csv(client, db):
    payment = paid_booking(db, amount="40.00", tier=PriceTier.FULL)
    response = export(client)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert (
        'filename="plati-2030-01-01-2030-01-31.csv"'
        in response.headers["content-disposition"]
    )
    text = response.content.decode("utf-8-sig")
    assert payment.receipt_number in text
    assert "Preț întreg" in text
    assert "Încasat (lei);40.00" in text
    assert "Net (lei);40.00" in text


def test_export_xlsx_keeps_numbers(client, db):
    paid_booking(db, amount="40.00")
    response = export(client, format="xlsx")
    assert response.status_code == 200
    sheet = load_workbook(io.BytesIO(response.content)).active
    values = [c.value for c in sheet[5]]
    assert values[6] == 40.0
    assert sheet.title == "Plăți"


def test_export_pdf(client, db):
    paid_booking(db)
    response = export(client, format="pdf")
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")


def test_export_only_includes_the_period(client, db):
    inside = paid_booking(db, hour=10)
    outside = paid_booking(db, hour=11, created_at=datetime(2029, 12, 1, 9))
    text = export(client).content.decode("utf-8-sig")
    assert inside.receipt_number in text
    assert outside.receipt_number not in text


def test_export_formula_cells_are_neutralised(client, db):
    paid_booking(db, receipt="=HYPERLINK(1)")
    text = export(client).content.decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in text


@pytest.mark.parametrize(
    "params",
    [
        {"format": "docx"},
        {"from": None},
        {"format": None},
        {"from": "2030-02-01"},
        {"from": "2028-01-01"},
    ],
)
def test_export_validation(client, params):
    query = {"from": "2030-01-01", "to": "2030-01-31", "format": "csv", **params}
    query = {k: v for k, v in query.items() if v is not None}
    response = client.get(f"{URL}/export", params=query, headers=headers(ADMIN))
    assert response.status_code == 400


# ---------- rambursări la anulări ----------


def test_admin_cancellation_refunds_the_payment(client, db):
    payment = paid_booking(db)
    response = client.post(
        f"/v1/admin/bookings/{payment.booking_id}/cancel",
        json={"reason": "Terenul este inundat."},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["refund"]["amount"] == {"amount": 15.0, "currency": "RON"}
    assert data["refund"]["initiatedBy"] == "administrator"
    assert data["booking"]["payment"]["status"] == "refunded"
    assert fresh(db, payment).status == PaymentStatus.REFUNDED
    notice = db.scalars(
        select(Notification).where(
            Notification.category == NotificationCategory.CANCELLATION
        )
    ).one()
    assert "Plata de 15,00 lei a fost rambursată integral." in notice.body


def test_admin_cancellation_of_an_unpaid_booking_cancels_the_payment(client, db):
    payment = paid_booking(db, status=PaymentStatus.PENDING)
    response = client.post(
        f"/v1/admin/bookings/{payment.booking_id}/cancel",
        json={"reason": "Terenul este inundat."},
        headers=headers(ADMIN),
    )
    assert response.json()["refund"] is None
    assert fresh(db, payment).status == PaymentStatus.CANCELLED
    assert db.scalar(select(func.count()).select_from(Refund)) == 0


def test_admin_cancellation_without_payment(client, db):
    booking = make_booking(db)
    response = client.post(
        f"/v1/admin/bookings/{booking.id}/cancel",
        json={"reason": "Terenul este inundat."},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200
    assert response.json()["refund"] is None
    assert response.json()["booking"]["payment"] is None


def incident_body(**overrides) -> dict:
    return {
        "facilityId": TEREN,
        "type": "repair",
        "startTime": at(8, 8),
        "endTime": at(8, 14),
        "publicReason": "Reparație la gazon",
        "notifyChannels": ["in_app"],
        "confirmed": True,
        **overrides,
    }


def test_maintenance_preview_and_refund(client, db):
    first = paid_booking(db, hour=10, amount="15.00")
    second = paid_booking(db, DARIA, hour=11, amount="40.00", tier=PriceTier.FULL)
    paid_booking(db, hour=12, status=PaymentStatus.PENDING)
    preview = client.post(
        "/v1/admin/incidents/preview", json=incident_body(), headers=headers(ADMIN)
    ).json()
    assert preview["paymentsToRefund"] == 2
    assert preview["refundTotal"] == {"amount": 55.0, "currency": "RON"}

    response = client.post(
        "/v1/admin/incidents", json=incident_body(), headers=headers(ADMIN)
    )
    assert response.status_code == 201, response.text
    for payment in (first, second):
        assert fresh(db, payment).status == PaymentStatus.REFUNDED
    refunds = db.scalars(select(Refund)).all()
    assert {r.initiated_by for r in refunds} == {CancellationSource.MAINTENANCE}
    assert len(audit(db, AuditEventType.PAYMENT_REFUNDED)) == 2


def activity_body(**overrides) -> dict:
    return {
        "name": "Curs de baschet",
        "type": "course",
        "facilityId": SALA,
        "organizer": "FEFS · Secretariat",
        "startTime": at(8, 10),
        "endTime": at(8, 12),
        "recurrence": {"frequency": "none", "until": None},
        **overrides,
    }


def test_university_activity_preview_and_refund(client, db):
    payment = paid_booking(
        db, facility=SALA, hour=10, amount="35.00", tier=PriceTier.FULL
    )
    preview = client.post(
        "/v1/admin/activities/preview", json=activity_body(), headers=headers(ADMIN)
    ).json()
    assert preview["paymentsToRefund"] == 1
    assert preview["refundTotal"]["amount"] == 35.0

    response = client.post(
        "/v1/admin/activities",
        json=activity_body(resolveConflicts=True),
        headers=headers(ADMIN),
    )
    assert response.status_code == 201, response.text
    assert fresh(db, payment).status == PaymentStatus.REFUNDED
    refund_row = db.scalars(select(Refund)).one()
    assert refund_row.initiated_by == CancellationSource.UNIVERSITY_ACTIVITY
    notice = db.scalars(
        select(Notification).where(
            Notification.category == NotificationCategory.UNIVERSITY_ACTIVITY
        )
    ).one()
    assert "35,00 lei" in notice.body


# ---------- rezervările campusului ----------


def test_admin_bookings_show_the_payment(client, db):
    payment = paid_booking(db, amount="40.00", tier=PriceTier.FULL)
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 12))
    data = client.get("/v1/admin/bookings", headers=headers(ADMIN)).json()
    by_id = {b["id"]: b for b in data["items"]}
    paid = by_id[payment.booking_id]
    assert paid["priceTier"] == "full"
    assert paid["price"] == {"amount": 40.0, "currency": "RON"}
    assert paid["payment"]["id"] == payment.id
    assert paid["payment"]["status"] == "succeeded"
    others = [b for b in data["items"] if b["id"] != payment.booking_id]
    assert others[0]["payment"] is None and others[0]["price"] is None

    details = client.get(
        f"/v1/admin/bookings/{payment.booking_id}", headers=headers(ADMIN)
    ).json()
    assert details["payment"]["amount"]["amount"] == 40.0


def test_admin_bookings_filter_by_payment_status(client, db):
    paid = paid_booking(db, hour=10)
    pending = paid_booking(db, DARIA, hour=11, status=PaymentStatus.PENDING)

    def ids(status):
        data = client.get(
            "/v1/admin/bookings",
            params={"paymentStatus": status},
            headers=headers(ADMIN),
        ).json()
        return [b["id"] for b in data["items"]]

    assert ids("succeeded") == [paid.booking_id]
    assert ids("pending") == [pending.booking_id]
    response = client.get(
        "/v1/admin/bookings", params={"paymentStatus": "x"}, headers=headers(ADMIN)
    )
    assert response.status_code == 400


def test_user_bookings_tab_shows_the_payment(client, db):
    payment = paid_booking(db)
    data = client.get(
        f"/v1/admin/users/{ANDREI}/bookings", headers=headers(ADMIN)
    ).json()
    assert data["items"][0]["payment"]["id"] == payment.id


# ---------- raportul ----------


def test_report_revenue(client, db):
    paid_booking(db, ANDREI, TEREN, hour=10, amount="40.00", tier=PriceTier.FULL)
    refunded = paid_booking(db, DARIA, FITNESS, hour=11, amount="10.00")
    assert refund(client, refunded.id).status_code == 200
    paid_booking(db, hour=12, status=PaymentStatus.PENDING)
    report = client.get(
        "/v1/admin/reports/summary",
        params={"from": "2030-01-01", "to": "2030-01-31"},
        headers=headers(ADMIN),
    ).json()
    assert report["revenue"] == {
        "collected": {"amount": 50.0, "currency": "RON"},
        "refunded": {"amount": 10.0, "currency": "RON"},
        "net": {"amount": 40.0, "currency": "RON"},
        "reducedPriceBookings": 1,
        "fullPriceBookings": 1,
    }
    by_facility = {
        r["facilityId"]: r["revenue"]["amount"] for r in report["byFacility"]
    }
    assert by_facility[TEREN] == 40.0
    assert by_facility[FITNESS] == 0.0

    other_month = client.get(
        "/v1/admin/reports/summary",
        params={"from": "2030-02-01", "to": "2030-02-28"},
        headers=headers(ADMIN),
    ).json()
    assert other_month["revenue"]["collected"]["amount"] == 0.0


def test_report_exports_include_revenue(client, db):
    paid_booking(db, amount="40.00", tier=PriceTier.FULL)
    params = {"from": "2030-01-01", "to": "2030-01-31"}
    csv = client.get(
        "/v1/admin/reports/export",
        params={**params, "format": "csv"},
        headers=headers(ADMIN),
    ).content.decode("utf-8-sig")
    assert "Încasat (lei)" in csv and "40.00" in csv
    for fmt in ("xlsx", "pdf"):
        response = client.get(
            "/v1/admin/reports/export",
            params={**params, "format": fmt},
            headers=headers(ADMIN),
        )
        assert response.status_code == 200


# ---------- prețurile facilităților ----------


def facility_body(**overrides) -> dict:
    return {
        "name": "Teren de tenis",
        "sports": ["tennis"],
        "openingTime": "09:00",
        "closingTime": "18:00",
        "fullPrice": 30,
        "reducedPrice": 12.5,
        **overrides,
    }


def set_prices(db, facility_id=TEREN, full="40.00", reduced="15.00") -> None:
    """Prețurile unei facilități (în teste, cele din seed sunt 0)."""
    facility = db.get(Facility, facility_id)
    facility.full_price, facility.reduced_price = Decimal(full), Decimal(reduced)
    db.commit()


def test_facility_prices_are_saved_and_shown(client, db):
    set_prices(db)
    response = client.post(
        "/v1/admin/facilities", json=facility_body(), headers=headers(ADMIN)
    )
    assert response.status_code == 201, response.text
    assert response.json()["pricing"] == {
        "currency": "RON",
        "fullPrice": 30.0,
        "reducedPrice": 12.5,
    }
    facility = db.get(Facility, response.json()["id"])
    assert facility.reduced_price == Decimal("12.50")
    catalog = client.get("/v1/facilities", headers=headers(ANDREI)).json()
    public = next(f for f in catalog["items"] if f["id"] == TEREN)
    assert public["pricing"] == {
        "currency": "RON",
        "fullPrice": 40.0,
        "reducedPrice": 15.0,
    }


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"reducedPrice": 31}, "INVALID_PRICING"),
        ({"fullPrice": -1}, "VALIDATION_ERROR"),
        ({"fullPrice": 10001}, "VALIDATION_ERROR"),
        ({"reducedPrice": 1.234}, "VALIDATION_ERROR"),
        ({"fullPrice": None}, "VALIDATION_ERROR"),
        ({"fullPrice": "NaN"}, "VALIDATION_ERROR"),
    ],
)
def test_invalid_prices(client, overrides, code):
    payload = {k: v for k, v in facility_body(**overrides).items() if v is not None}
    response = client.post("/v1/admin/facilities", json=payload, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == code


def test_price_change_is_logged(client, db):
    set_prices(db)
    facility = db.get(Facility, TEREN)
    body = {
        "name": facility.name,
        "description": facility.description,
        "campus": facility.location,
        "sports": list(facility.sports),
        "amenities": list(facility.amenities),
        "openingTime": f"{facility.opening_time:%H:%M}",
        "closingTime": f"{facility.closing_time:%H:%M}",
        "fullPrice": 45,
        "reducedPrice": 15,
    }
    response = client.put(
        f"/v1/admin/facilities/{TEREN}", json=body, headers=headers(ADMIN)
    )
    assert response.status_code == 200, response.text
    assert response.json()["pricing"]["fullPrice"] == 45.0
    [entry] = audit(db, AuditEventType.FACILITY_UPDATED)
    assert "Preț întreg: 40,00 lei → 45,00 lei" in entry.description
    assert "Preț redus" not in entry.description
