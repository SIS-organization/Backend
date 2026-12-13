"""KAN-58: deblocarea anticipată (`POST /admin/incidents/{id}/reopen`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
"""

from datetime import datetime

import pytest
from sqlalchemy import func, select

from app.models import (
    AuditEventType,
    AuditLogEntry,
    BlockedSlot,
    Booking,
    BookingStatus,
    Incident,
    IncidentStatus,
    IncidentType,
    Notification,
    NotificationCategory,
    WaitlistEntry,
    WaitlistStatus,
)
from app.services import audit_service
from tests.conftest import (
    ADMIN,
    ANDREI,
    DARIA,
    ELENA,
    FAKE_NOW,
    TEREN,
    VLAD,
    headers,
    make_booking,
)

URL = "/v1/admin/incidents"
BLOCK_START = "2030-01-08T08:00:00+02:00"  # marți 8 ianuarie, 08:00
BLOCK_END = "2030-01-08T14:00:00+02:00"
REOPEN_FROM = "2030-01-08T11:00:00+02:00"


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def block(client, start=BLOCK_START, end=BLOCK_END) -> dict:
    """O închidere aplicată prin API: Teren, implicit marți 8 ianuarie, 08–14."""
    response = client.post(
        URL,
        json={
            "facilityId": TEREN,
            "type": "repair",
            "startTime": start,
            "endTime": end,
            "publicReason": "Reparație la gazon",
            "confirmed": True,
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 201, response.text
    return response.json()


def reopen(client, incident_id: int, reopen_from=REOPEN_FROM, user=ADMIN, **extra):
    payload = {"reopenFrom": reopen_from, "safetyConfirmed": True, **extra}
    return client.post(
        f"{URL}/{incident_id}/reopen", json=payload, headers=headers(user)
    )


def reopened(client, incident_id: int, reopen_from=REOPEN_FROM) -> dict:
    response = reopen(client, incident_id, reopen_from)
    assert response.status_code == 200, response.text
    return response.json()


def book(client, hour: int, user=ANDREI, day=8):
    return client.post(
        "/v1/bookings",
        json={
            "facilityId": TEREN,
            "startTime": at(day, hour),
            "endTime": at(day, hour + 1),
        },
        headers=headers(user),
    )


def count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where))


# ---------- deblocarea ----------


def test_reopen_returns_the_incident(client, db):
    incident = block(client)
    data = reopened(client, incident["id"])
    assert data["status"] == "reopened_early"
    assert data["reopenedAt"] == "2030-01-08T11:00:00+02:00"
    assert data["endTime"] == "2030-01-08T14:00:00+02:00"  # perioada planificată
    stored = db.get(Incident, incident["id"])
    db.refresh(stored)
    assert stored.status == IncidentStatus.REOPENED_EARLY
    assert stored.reopened_from == datetime(2030, 1, 8, 11)
    assert stored.reopened_at == FAKE_NOW
    assert stored.reopened_by_user_id == ADMIN


def test_remaining_hours_become_free(client, db):
    incident = block(client)
    reopened(client, incident["id"])
    slot = db.scalars(select(BlockedSlot)).one()
    db.refresh(slot)
    assert (slot.start_time, slot.end_time) == (
        datetime(2030, 1, 8, 8),
        datetime(2030, 1, 8, 11),
    )
    assert book(client, 11).status_code == 201
    assert book(client, 13, user=DARIA).status_code == 201
    still_blocked = book(client, 10, user=ELENA)
    assert still_blocked.status_code == 409
    assert still_blocked.json()["code"] == "FACILITY_UNDER_MAINTENANCE"


def test_reopen_from_the_start_lifts_the_whole_block(client, db):
    incident = block(client)
    reopened(client, incident["id"], at(8, 8))
    assert count(db, BlockedSlot) == 0
    assert book(client, 8).status_code == 201


def test_reopen_in_the_current_hour(client, db):
    """Blocare urgentă începută acum (09:00), redeschisă tot acum."""
    incident = block(client, at(7, 9), at(7, 12))
    data = reopened(client, incident["id"], at(7, 9))
    assert data["reopenedAt"] == "2030-01-07T09:00:00+02:00"
    assert count(db, BlockedSlot) == 0


def test_cancelled_bookings_are_not_reactivated(client, db):
    early = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    late = make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 12))
    incident = block(client)
    reopened(client, incident["id"])
    db.expire_all()
    assert db.get(Booking, early.id).status == BookingStatus.CANCELLED
    assert db.get(Booking, late.id).status == BookingStatus.CANCELLED


def test_counters_stay_as_at_the_closure(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 12))
    incident = block(client)
    data = reopened(client, incident["id"])
    assert data["affectedBookings"] == incident["affectedBookings"] == 1
    assert data["quotasRefunded"] == incident["quotasRefunded"]
    assert data["notifiedUsers"] == incident["notifiedUsers"]


def test_holders_of_freed_hours_are_told_they_can_book_again(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))  # rămâne blocată
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 11))
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 12))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 13))
    incident = block(client)
    reopened(client, incident["id"])
    notes = list(
        db.scalars(
            select(Notification)
            .where(Notification.category == NotificationCategory.REOPENING)
            .order_by(Notification.user_id)
        )
    )
    assert [n.user_id for n in notes] == [DARIA, ELENA]  # o singură dată fiecare
    assert all(n.incident_id == incident["id"] for n in notes)
    assert all(n.booking_id is None for n in notes)
    assert notes[0].title == "Teren s-a redeschis mai devreme"
    assert "de la 08.01.2030, 11:00" in notes[0].body
    assert "nu se reactivează" in notes[0].body


def test_waitlist_gets_offers_for_freed_places(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 12))
    entry = WaitlistEntry(
        user_id=DARIA,
        facility_id=TEREN,
        start_time=datetime(2030, 1, 8, 12),
        end_time=datetime(2030, 1, 8, 13),
        status=WaitlistStatus.ACTIVE,
    )
    before = WaitlistEntry(
        user_id=VLAD,
        facility_id=TEREN,
        start_time=datetime(2030, 1, 8, 10),
        end_time=datetime(2030, 1, 8, 11),
        status=WaitlistStatus.ACTIVE,
    )
    db.add_all([entry, before])
    db.commit()
    incident = block(client)
    reopened(client, incident["id"])
    db.expire_all()
    assert db.get(WaitlistEntry, entry.id).status == WaitlistStatus.OFFERED
    assert db.get(WaitlistEntry, before.id).status == WaitlistStatus.ACTIVE  # blocată
    assert (
        count(
            db,
            Notification,
            Notification.category == NotificationCategory.WAITLIST_OFFER,
        )
        == 1
    )


def test_reopening_is_logged(client, db):
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 12))
    incident = block(client)
    reopened(client, incident["id"])
    entry = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.FACILITY_REOPENED
        )
    ).one()
    assert entry.actor_user_id == ADMIN
    assert entry.incident_id == incident["id"]
    assert entry.facility_id == TEREN
    assert entry.reference == incident["code"]
    assert entry.title == "Deblocare anticipată"
    assert entry.description == (
        "Teren redevine disponibilă de la 08.01.2030, 11:00 (blocarea era până la "
        "08.01.2030, 14:00). Siguranța a fost confirmată de echipa tehnică."
    )
    assert entry.result == "Redeschisă · 1 persoană anunțată"
    sent = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.NOTIFICATION_SENT,
            AuditLogEntry.title == "Notificare despre redeschidere",
        )
    ).one()
    assert sent.actor_user_id is None
    assert sent.target_user_id == DARIA


def test_new_closure_fits_in_the_freed_hours(client):
    incident = block(client)
    reopened(client, incident["id"])
    block(client, at(8, 11), at(8, 14))


def test_failure_rolls_everything_back(client, db, monkeypatch):
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 12))
    incident = block(client)
    original = audit_service.AuditService.record

    def failing(self, event_type, *args, **kwargs):
        if event_type == AuditEventType.FACILITY_REOPENED:
            raise RuntimeError("jurnal indisponibil")
        return original(self, event_type, *args, **kwargs)

    monkeypatch.setattr(audit_service.AuditService, "record", failing)
    # Eroarea neprevăzută devine 500 INTERNAL_ERROR (KAN-92).
    assert reopen(client, incident["id"]).status_code == 500
    db.rollback()
    db.expire_all()
    stored = db.get(Incident, incident["id"])
    assert stored.status == IncidentStatus.ACTIVE
    assert stored.reopened_from is None
    slot = db.scalars(select(BlockedSlot)).one()
    assert slot.end_time == datetime(2030, 1, 8, 14)
    assert (
        count(db, Notification, Notification.category == NotificationCategory.REOPENING)
        == 0
    )


# ---------- confirmare și stare ----------


def test_safety_confirmation_is_required(client, db):
    incident = block(client)
    response = reopen(client, incident["id"], safetyConfirmed=False)
    assert response.status_code == 422
    assert response.json()["code"] == "SAFETY_CONFIRMATION_REQUIRED"
    assert db.get(Incident, incident["id"]).status == IncidentStatus.ACTIVE


@pytest.mark.parametrize("field", ["reopenFrom", "safetyConfirmed"])
def test_required_fields(client, field):
    incident = block(client)
    payload = {"reopenFrom": at(8, 11), "safetyConfirmed": True}
    del payload[field]
    response = client.post(
        f"{URL}/{incident['id']}/reopen", json=payload, headers=headers(ADMIN)
    )
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_cannot_reopen_twice(client):
    incident = block(client)
    reopened(client, incident["id"])
    response = reopen(client, incident["id"], at(8, 9))
    assert response.status_code == 409
    assert response.json()["code"] == "INCIDENT_NOT_ACTIVE"


def test_finished_closure_is_shown_as_closed(client, db):
    past = Incident(
        facility_id=TEREN,
        type=IncidentType.MAINTENANCE,
        public_reason="Mentenanță programată",
        start_time=datetime(2030, 1, 6, 8),
        end_time=datetime(2030, 1, 6, 12),
        created_by_user_id=ADMIN,
    )
    db.add(past)
    db.commit()
    response = client.get(f"{URL}/{past.id}", headers=headers(ADMIN))
    assert response.json()["status"] == "closed"
    response = reopen(client, past.id, at(6, 10))
    assert response.status_code == 409
    assert response.json()["code"] == "INCIDENT_NOT_ACTIVE"


# ---------- ora de redeschidere ----------


@pytest.mark.parametrize(
    "reopen_from",
    [
        "2030-01-08T11:30:00+02:00",  # nu e la oră fixă
        at(8, 7),  # înainte de blocare
        at(8, 14),  # chiar sfârșitul (nu mai e nimic de redeschis)
        at(8, 16),  # după blocare
    ],
)
def test_reopen_hour_must_be_inside_the_block(client, reopen_from):
    incident = block(client)
    response = reopen(client, incident["id"], reopen_from)
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TIME_RANGE"


def test_reopen_hour_cannot_be_in_the_past(client, db):
    """Blocare 08–12 azi (inserată direct); la 09:00, ora 08:00 a trecut."""
    incident = Incident(
        facility_id=TEREN,
        type=IncidentType.REPAIR,
        public_reason="Reparație la gazon",
        start_time=datetime(2030, 1, 7, 8),
        end_time=datetime(2030, 1, 7, 12),
        created_by_user_id=ADMIN,
    )
    db.add(incident)
    db.commit()
    response = reopen(client, incident.id, at(7, 8))
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TIME_RANGE"
    assert reopen(client, incident.id, at(7, 9)).status_code == 200


def test_time_zone_is_converted(client):
    incident = block(client)
    data = reopened(client, incident["id"], "2030-01-08T09:00:00Z")  # 11:00 local
    assert data["reopenedAt"] == "2030-01-08T11:00:00+02:00"


# ---------- acces ----------


def test_unknown_incident_is_404(client):
    response = reopen(client, 999)
    assert response.status_code == 404


@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins_can_reopen(client, db, user):
    incident = block(client)
    assert reopen(client, incident["id"], user=user).status_code == 403
    assert db.get(Incident, incident["id"]).status == IncidentStatus.ACTIVE


def test_requires_authentication(client):
    incident = block(client)
    response = client.post(
        f"{URL}/{incident['id']}/reopen",
        json={"reopenFrom": at(8, 11), "safetyConfirmed": True},
    )
    assert response.status_code == 401
