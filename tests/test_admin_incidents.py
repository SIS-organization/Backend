"""KAN-57: închiderea de mentenanță (`POST /admin/incidents`) și detaliile ei.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
"""

from datetime import datetime

import pytest
from sqlalchemy import func, select

from app.models import (
    AuditEventType,
    AuditLogEntry,
    BlockedSlot,
    BlockReason,
    Booking,
    BookingStatus,
    Incident,
    IncidentStatus,
    Notification,
    NotificationCategory,
    WaitlistEntry,
    WaitlistStatus,
)
from app.models.enums import CancellationSource
from app.services import audit_service
from tests.conftest import (
    ADMIN,
    ANDREI,
    DARIA,
    ELENA,
    SALA,
    TEREN,
    VLAD,
    headers,
    make_booking,
)

URL = "/v1/admin/incidents"


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def body(**overrides) -> dict:
    """O blocare validă și confirmată: Teren, marți 8 ianuarie 2030, 08:00–14:00."""
    return {
        "facilityId": TEREN,
        "type": "repair",
        "startTime": at(8, 8),
        "endTime": at(8, 14),
        "publicReason": "Reparație la gazon",
        "internalNote": "Echipa vine la 7:30.",
        "notifyChannels": ["push", "email"],
        "confirmed": True,
        **overrides,
    }


def post(client, payload: dict | None = None, user=ADMIN):
    return client.post(URL, json=payload or body(), headers=headers(user))


def created(client, payload: dict | None = None) -> dict:
    response = post(client, payload)
    assert response.status_code == 201, response.text
    return response.json()


def preview(client, payload: dict | None = None) -> dict:
    response = client.post(
        f"{URL}/preview", json=payload or body(), headers=headers(ADMIN)
    )
    assert response.status_code == 200, response.text
    return response.json()


def waiting(db, user_id: int, facility=TEREN, day=8, hour=10, status=None):
    """O intrare pe lista de așteptare, inserată direct."""
    entry = WaitlistEntry(
        user_id=user_id,
        facility_id=facility,
        start_time=datetime(2030, 1, day, hour),
        end_time=datetime(2030, 1, day, hour + 1),
        status=status or WaitlistStatus.ACTIVE,
    )
    db.add(entry)
    db.commit()
    return entry


def count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where))


def log_types(db, incident_id: int) -> list[AuditEventType]:
    return list(
        db.scalars(
            select(AuditLogEntry.type)
            .where(AuditLogEntry.incident_id == incident_id)
            .order_by(AuditLogEntry.id)
        )
    )


# ---------- blocarea ----------


def test_create_returns_the_incident(client, db):
    response = post(client)
    assert response.status_code == 201, response.text
    data = response.json()
    assert response.headers["Location"] == f"/v1/admin/incidents/{data['id']}"
    assert data["code"] == f"INC-{data['id']}"
    assert data["facility"] == {"id": TEREN, "name": "Teren"}
    assert data["type"] == "repair"
    assert data["status"] == "active"
    assert data["publicReason"] == "Reparație la gazon"
    assert data["startTime"] == "2030-01-08T08:00:00+02:00"
    assert data["endTime"] == "2030-01-08T14:00:00+02:00"
    assert data["reopenedAt"] is None
    assert data["affectedBookings"] == 0
    assert data["quotasRefunded"] == 0
    assert data["notifiedUsers"] == 0
    assert data["pendingNotifications"] == 0
    assert data["createdBy"] == {"id": ADMIN, "name": "Administrator Baza Sportiva"}
    assert data["createdAt"].endswith("+02:00")

    incident = db.get(Incident, data["id"])
    assert incident.internal_note == "Echipa vine la 7:30."
    assert incident.notify_channels == ["push", "email"]
    assert incident.created_by_user_id == ADMIN


def test_facility_is_blocked_for_the_period(client, db):
    data = created(client)
    slot = db.scalars(select(BlockedSlot)).one()
    assert slot.incident_id == data["id"]
    assert slot.activity_id is None
    assert (slot.start_time, slot.end_time) == (
        datetime(2030, 1, 8, 8),
        datetime(2030, 1, 8, 14),
    )
    assert slot.reason == BlockReason.REPAIR
    assert slot.description == "Reparație la gazon"
    assert slot.created_by_user_id == ADMIN


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("urgent_cleaning", BlockReason.CLEANING),
        ("scheduled_cleaning", BlockReason.CLEANING),
        ("repair", BlockReason.REPAIR),
        ("equipment_failure", BlockReason.REPAIR),
        ("maintenance", BlockReason.MAINTENANCE),
    ],
)
def test_block_reason_follows_the_type(client, db, kind, reason):
    created(client, body(type=kind))
    assert db.scalars(select(BlockedSlot.reason)).one() == reason


def test_blocked_period_cannot_be_booked(client):
    created(client)
    response = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, "startTime": at(8, 10), "endTime": at(8, 11)},
        headers=headers(ANDREI),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "FACILITY_UNDER_MAINTENANCE"


def test_blocked_period_shows_as_maintenance(client):
    created(client)
    response = client.get(
        f"/v1/facilities/{TEREN}/availability",
        params={"from": "2030-01-08", "to": "2030-01-08"},
        headers=headers(ANDREI),
    )
    assert response.status_code == 200, response.text
    assert "maintenance" in response.text


def test_cancels_only_overlapping_bookings(client, db):
    inside = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    after = make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 14))
    other = make_booking(db, ELENA, SALA, datetime(2030, 1, 8, 9))
    data = created(client)
    db.expire_all()
    assert db.get(Booking, inside.id).status == BookingStatus.CANCELLED
    assert db.get(Booking, inside.id).cancelled_by == CancellationSource.MAINTENANCE
    assert db.get(Booking, inside.id).cancel_reason == "Reparație la gazon"
    assert db.get(Booking, after.id).status == BookingStatus.CONFIRMED
    assert db.get(Booking, other.id).status == BookingStatus.CONFIRMED
    assert data["affectedBookings"] == 1


def test_finished_booking_is_not_touched(client, db):
    """Blocare urgentă din ora curentă: rezervarea 08–09 s-a terminat deja."""
    done = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 7, 8))
    current = make_booking(db, DARIA, TEREN, datetime(2030, 1, 7, 9))
    data = created(client, body(startTime=at(7, 9), endTime=at(7, 12)))
    db.expire_all()
    assert db.get(Booking, done.id).status == BookingStatus.CONFIRMED
    assert db.get(Booking, current.id).status == BookingStatus.CANCELLED
    assert data["affectedBookings"] == 1


def test_counters_quota_and_notified_people(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 11))
    make_booking(db, VLAD, TEREN, datetime(2030, 1, 8, 12))
    waiting(db, DARIA, hour=10)
    data = created(client)
    assert data["affectedBookings"] == 4
    assert data["quotasRefunded"] == 2  # doar rezervările studentului Andrei
    assert data["notifiedUsers"] == 4  # Andrei, Elena, Vlad + Daria (așteaptă)


def test_matches_the_preview(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 11))
    before = preview(client)
    data = created(client)
    assert data["affectedBookings"] == before["affectedCount"]
    assert data["quotasRefunded"] == before["quotaRefunds"]


def test_holders_get_a_notification_per_booking(client, db):
    first = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    professor = make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 11))
    data = created(client)
    notes = list(
        db.scalars(
            select(Notification)
            .where(Notification.booking_id.is_not(None))
            .order_by(Notification.id)
        )
    )
    assert [n.user_id for n in notes] == [ANDREI, ANDREI, ELENA]
    assert all(n.incident_id == data["id"] for n in notes)
    assert all(n.category == NotificationCategory.MAINTENANCE for n in notes)
    andrei = notes[0]
    assert andrei.booking_id == first.id
    assert andrei.title == f"Rezervarea USV-0108-{first.id} a fost anulată"
    assert "Teren, 08.01.2030, 09:00–10:00" in andrei.body
    assert "Motiv: Reparație la gazon." in andrei.body
    assert "restituită" in andrei.body
    elena = notes[2]
    assert elena.booking_id == professor.id
    assert "restituită" not in elena.body


@pytest.mark.parametrize(
    ("kind", "category"),
    [
        ("urgent_cleaning", NotificationCategory.INCIDENT_URGENT),
        ("equipment_failure", NotificationCategory.INCIDENT_URGENT),
        ("scheduled_cleaning", NotificationCategory.MAINTENANCE),
    ],
)
def test_urgent_types_send_urgent_alerts(client, db, kind, category):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    created(client, body(type=kind))
    assert db.scalars(select(Notification.category)).one() == category


def test_waitlist_is_only_informed(client, db):
    entry = waiting(db, DARIA, hour=10)
    waiting(db, DARIA, hour=11)  # aceeași persoană: o singură notificare
    waiting(db, VLAD, hour=16)  # după blocare
    data = created(client)
    notes = list(db.scalars(select(Notification)))
    assert len(notes) == 1
    note = notes[0]
    assert note.user_id == DARIA
    assert note.booking_id is None
    assert note.incident_id == data["id"]
    assert note.category == NotificationCategory.MAINTENANCE
    assert note.title == "Teren: închidere temporară"
    assert "Teren · 08.01.2030, 08:00–14:00" in note.body
    db.expire_all()
    # Intrarea rămâne (nu primește ofertă: intervalul este blocat).
    assert db.get(WaitlistEntry, entry.id).status == WaitlistStatus.ACTIVE


def test_holder_who_also_waits_gets_one_notice(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    waiting(db, ANDREI, hour=12)
    data = created(client)
    assert count(db, Notification) == 1
    assert data["notifiedUsers"] == 1


def test_freed_places_are_not_offered_to_the_waitlist(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    entry = waiting(db, DARIA, hour=10)
    created(client)
    db.expire_all()
    assert db.get(WaitlistEntry, entry.id).status == WaitlistStatus.ACTIVE
    assert (
        count(
            db,
            Notification,
            Notification.category == NotificationCategory.WAITLIST_OFFER,
        )
        == 0
    )


def test_everything_is_logged(client, db):
    booking = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 11))
    waiting(db, DARIA, hour=12)
    data = created(client)
    assert log_types(db, data["id"]) == [
        AuditEventType.BOOKING_CANCELLED,  # Andrei
        AuditEventType.QUOTA_REFUNDED,  # Andrei (student)
        AuditEventType.BOOKING_CANCELLED,  # Elena
        AuditEventType.NOTIFICATION_SENT,  # Andrei
        AuditEventType.NOTIFICATION_SENT,  # Daria
        AuditEventType.NOTIFICATION_SENT,  # Elena
        AuditEventType.MAINTENANCE_CLOSURE,
    ]
    closure = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.MAINTENANCE_CLOSURE
        )
    ).one()
    assert closure.actor_user_id == ADMIN
    assert closure.facility_id == TEREN
    assert closure.reference == f"INC-{data['id']}"
    assert closure.title == "Blocare aplicată"
    assert closure.description == (
        "Reparație · Teren · 08.01.2030, 08:00–14:00 · Reparație la gazon"
    )
    assert closure.result == (
        "Activă · 2 rezervări anulate · 1 cotă restituită · 3 persoane notificate"
    )
    cancelled = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.BOOKING_CANCELLED
        )
    ).first()
    assert cancelled.actor_user_id == ADMIN
    assert cancelled.target_user_id == ANDREI
    assert cancelled.reference == f"USV-0108-{booking.id}"
    assert cancelled.result == "Anulată din cauza mentenanței"
    sent = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.NOTIFICATION_SENT
        )
    ).first()
    assert sent.actor_user_id is None  # trimisă de sistem
    assert sent.description == f"INC-{data['id']} · canale: push, email"


def test_closure_without_impact_logs_one_entry(client, db):
    data = created(client)
    assert log_types(db, data["id"]) == [AuditEventType.MAINTENANCE_CLOSURE]
    entry = db.scalars(select(AuditLogEntry)).one()
    assert entry.result == "Activă"


def test_closure_appears_in_the_audit_api(client):
    data = created(client)
    response = client.get(
        "/v1/admin/audit-log",
        params={"type": "maintenance_closure"},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200
    assert response.json()["items"][0]["reference"] == data["code"]


def test_channels_are_deduplicated(client, db):
    data = created(client, body(notifyChannels=["sms", "sms", "in_app"]))
    assert db.get(Incident, data["id"]).notify_channels == ["sms", "in_app"]


def test_default_channels(client, db):
    payload = body()
    del payload["notifyChannels"]
    data = created(client, payload)
    assert db.get(Incident, data["id"]).notify_channels == ["sms", "push", "email"]


def test_empty_internal_note_is_stored_as_null(client, db):
    data = created(client, body(internalNote="   "))
    assert db.get(Incident, data["id"]).internal_note is None


# ---------- confirmare și amprenta impactului ----------


def test_confirmation_is_required(client, db):
    response = post(client, body(confirmed=False))
    assert response.status_code == 422
    assert response.json()["code"] == "CONFIRMATION_REQUIRED"
    payload = body()
    del payload["confirmed"]
    assert post(client, payload).status_code == 422
    assert count(db, Incident) == 0


def test_invalid_interval_is_reported_before_confirmation(client):
    response = post(client, body(confirmed=False, endTime=at(8, 7)))
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TIME_RANGE"


def test_same_impact_token_is_accepted(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    token = preview(client)["impactToken"]
    response = post(client, body(impactToken=token))
    assert response.status_code == 201, response.text


def test_changed_impact_needs_a_new_review(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    token = preview(client)["impactToken"]
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 10))  # apare între timp
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 11))
    response = post(client, body(impactToken=token))
    assert response.status_code == 409
    problem = response.json()
    assert problem["code"] == "IMPACT_CHANGED_REVIEW_REQUIRED"
    assert problem["extensions"] == {"previousAffected": 1, "currentAffected": 3}
    assert count(db, Incident) == 0
    assert count(db, Booking, Booking.status == BookingStatus.CANCELLED) == 0


def test_cancelled_booking_also_changes_the_impact(client, db):
    booking = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    token = preview(client)["impactToken"]
    booking.status = BookingStatus.CANCELLED
    db.commit()
    response = post(client, body(impactToken=token))
    assert response.status_code == 409
    assert response.json()["extensions"] == {
        "previousAffected": 1,
        "currentAffected": 0,
    }


def test_token_for_another_interval_is_refused(client):
    token = preview(client, body(endTime=at(8, 12)))["impactToken"]
    response = post(client, body(impactToken=token))
    assert response.status_code == 409
    assert response.json()["code"] == "IMPACT_CHANGED_REVIEW_REQUIRED"


@pytest.mark.parametrize("token", ["0.fals", "abc", "", "9999999.x", "0.ăîșț"])
def test_forged_token_is_refused(client, token):
    response = post(client, body(impactToken=token))
    assert response.status_code == 409
    assert response.json()["extensions"]["currentAffected"] == 0


def test_too_long_token_is_400(client):
    assert post(client, body(impactToken="x" * 101)).status_code == 400


# ---------- suprapuneri ----------


def test_second_overlapping_closure_is_refused(client, db):
    first = created(client)
    response = post(client, body(startTime=at(8, 12), endTime=at(8, 16)))
    assert response.status_code == 409
    problem = response.json()
    assert problem["code"] == "INCIDENT_OVERLAP"
    assert first["code"] in problem["detail"]
    assert count(db, Incident) == 1


def test_adjacent_closure_is_fine(client, db):
    created(client)
    created(client, body(startTime=at(8, 14), endTime=at(8, 16)))
    assert count(db, BlockedSlot) == 2


def test_closure_over_a_university_activity_is_allowed(client, db):
    activity = client.post(
        "/v1/admin/activities",
        json={
            "name": "Curs de fotbal",
            "type": "course",
            "facilityId": TEREN,
            "organizer": "FEFS",
            "startTime": at(8, 10),
            "endTime": at(8, 12),
            "recurrence": {"frequency": "none", "until": None},
        },
        headers=headers(ADMIN),
    )
    assert activity.status_code == 201, activity.text
    created(client)
    assert count(db, BlockedSlot) == 2  # apariția activității rămâne


def test_activity_cannot_be_added_over_a_closure(client):
    created(client)
    response = client.post(
        "/v1/admin/activities",
        json={
            "name": "Curs de fotbal",
            "type": "course",
            "facilityId": TEREN,
            "organizer": "FEFS",
            "startTime": at(8, 10),
            "endTime": at(8, 12),
            "recurrence": {"frequency": "none", "until": None},
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "ACTIVITY_OVERLAPS_ACTIVITY"


# ---------- atomicitate ----------


def test_failure_rolls_everything_back(client, db, monkeypatch):
    """Dacă jurnalul nu poate fi scris, nu se aplică nimic (totul sau nimic)."""
    booking = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    waiting(db, DARIA, hour=12)
    original = audit_service.AuditService.record

    def failing(self, event_type, *args, **kwargs):
        if event_type == AuditEventType.MAINTENANCE_CLOSURE:
            raise RuntimeError("jurnal indisponibil")
        return original(self, event_type, *args, **kwargs)

    monkeypatch.setattr(audit_service.AuditService, "record", failing)
    # Eroarea neprevăzută devine 500 INTERNAL_ERROR (KAN-92).
    assert post(client).status_code == 500
    db.rollback()
    db.expire_all()
    assert db.get(Booking, booking.id).status == BookingStatus.CONFIRMED
    for model in (Incident, BlockedSlot, Notification, AuditLogEntry):
        assert count(db, model) == 0


# ---------- validare și acces ----------


def test_unknown_facility_is_404(client):
    assert post(client, body(facilityId=999)).status_code == 404


@pytest.mark.parametrize(
    ("start", "end"),
    [(at(8, 14), at(8, 8)), (at(6, 8), at(6, 20)), (at(8, 8), at(15, 9))],
)
def test_invalid_interval(client, start, end):
    response = post(client, body(startTime=start, endTime=end))
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TIME_RANGE"


@pytest.mark.parametrize(
    "overrides",
    [{"publicReason": "abc"}, {"type": "flood"}, {"notifyChannels": ["fax"]}],
)
def test_invalid_body_is_400(client, overrides):
    response = post(client, body(**overrides))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins_can_block(client, db, user):
    assert post(client, user=user).status_code == 403
    assert count(db, Incident) == 0


def test_requires_authentication(client):
    assert client.post(URL, json=body()).status_code == 401


# ---------- detaliile ----------


def test_get_incident(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    data = created(client)
    response = client.get(f"{URL}/{data['id']}", headers=headers(ADMIN))
    assert response.status_code == 200
    assert response.json() == data
    assert db.get(Incident, data["id"]).status == IncidentStatus.ACTIVE


def test_get_unknown_incident_is_404(client):
    response = client.get(f"{URL}/999", headers=headers(ADMIN))
    assert response.status_code == 404


@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins_see_incidents(client, user):
    data = created(client)
    response = client.get(f"{URL}/{data['id']}", headers=headers(user))
    assert response.status_code == 403
