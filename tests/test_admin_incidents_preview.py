"""KAN-56: previzualizarea impactului unei blocări (`/admin/incidents/preview`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
"""

from datetime import datetime

import pytest
from sqlalchemy import func, select

from app.models import (
    AuditLogEntry,
    BlockedSlot,
    BlockReason,
    Booking,
    BookingStatus,
    Incident,
    IncidentType,
    Notification,
    WaitlistEntry,
    WaitlistStatus,
)
from app.services.incident_service import impact_token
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

URL = "/v1/admin/incidents/preview"


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def body(**overrides) -> dict:
    """O blocare validă: Teren, marți 8 ianuarie 2030, 08:00–14:00."""
    return {
        "facilityId": TEREN,
        "type": "repair",
        "startTime": at(8, 8),
        "endTime": at(8, 14),
        "publicReason": "Reparație la gazon",
        **overrides,
    }


def post(client, payload: dict | None = None, user=ADMIN):
    return client.post(URL, json=payload or body(), headers=headers(user))


def preview(client, payload: dict | None = None) -> dict:
    response = post(client, payload)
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


def closure(db, start: datetime, end: datetime, facility=TEREN) -> Incident:
    """O închidere de mentenanță deja aplicată (incident + interval blocat)."""
    incident = Incident(
        facility_id=facility,
        type=IncidentType.MAINTENANCE,
        public_reason="Mentenanță programată",
        start_time=start,
        end_time=end,
        created_by_user_id=ADMIN,
    )
    db.add(incident)
    db.flush()
    db.add(
        BlockedSlot(
            facility_id=facility,
            start_time=start,
            end_time=end,
            reason=BlockReason.MAINTENANCE,
            incident_id=incident.id,
            created_by_user_id=ADMIN,
        )
    )
    db.commit()
    return incident


# ---------- impactul ----------


def test_no_bookings_means_no_impact(client):
    data = preview(client)
    assert data["facilityId"] == TEREN
    assert data["startTime"] == "2030-01-08T08:00:00+02:00"
    assert data["endTime"] == "2030-01-08T14:00:00+02:00"
    assert data["durationHours"] == 6
    assert data["affectedBookings"] == []
    assert data["affectedCount"] == 0
    assert data["quotaRefunds"] == 0
    assert data["waitlistInformed"] == 0
    assert data["channels"] == ["sms", "push", "email"]
    assert data["impactToken"]


def test_lists_overlapping_bookings_in_order(client, db):
    late = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 12))
    early = make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 9))
    data = preview(client)
    assert [b["bookingId"] for b in data["affectedBookings"]] == [early.id, late.id]
    first = data["affectedBookings"][0]
    assert first == {
        "bookingId": early.id,
        "code": f"USV-0108-{early.id}",
        "userName": "Elena Rusu",
        "userRole": "professor",
        "startTime": "2030-01-08T09:00:00+02:00",
        "endTime": "2030-01-08T10:00:00+02:00",
        "quotaWillBeRefunded": False,
    }
    assert data["affectedCount"] == 2


def test_only_students_get_quota_back(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 10))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 11))
    make_booking(db, VLAD, TEREN, datetime(2030, 1, 8, 12))
    data = preview(client)
    refunded = {
        b["userRole"]: b["quotaWillBeRefunded"] for b in data["affectedBookings"]
    }
    assert refunded == {"student": True, "professor": False, "external": False}
    assert data["affectedCount"] == 4
    assert data["quotaRefunds"] == 2


def test_ignores_other_facilities_cancelled_and_outside_bookings(client, db):
    make_booking(db, ANDREI, SALA, datetime(2030, 1, 8, 9))  # altă facilitate
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 14))  # imediat după
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 7))  # imediat înainte
    make_booking(
        db, VLAD, TEREN, datetime(2030, 1, 8, 10), status=BookingStatus.CANCELLED
    )
    assert preview(client)["affectedCount"] == 0


def test_booking_in_progress_counts_but_finished_one_does_not(client, db):
    """Blocare urgentă începută în ora curentă: rezervarea 08–09 s-a terminat."""
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 7, 8))
    current = make_booking(db, DARIA, TEREN, datetime(2030, 1, 7, 9))
    data = preview(client, body(startTime=at(7, 9), endTime=at(7, 12)))
    assert [b["bookingId"] for b in data["affectedBookings"]] == [current.id]


def test_multi_day_block_spans_days(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 20))
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 9, 10))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 10, 10))  # după blocare
    data = preview(client, body(startTime=at(8, 18), endTime=at(9, 18)))
    assert data["durationHours"] == 24
    assert data["affectedCount"] == 2


def test_counts_distinct_people_on_waitlist(client, db):
    waiting(db, ANDREI, hour=10)
    waiting(db, ANDREI, hour=11)  # aceeași persoană, alt interval
    waiting(db, DARIA, hour=12, status=WaitlistStatus.OFFERED)
    waiting(db, ELENA, hour=12, status=WaitlistStatus.EXPIRED)  # nu mai așteaptă
    waiting(db, VLAD, hour=15)  # după blocare
    waiting(db, VLAD, facility=SALA, hour=10)  # altă facilitate
    assert preview(client)["waitlistInformed"] == 2


def test_channels_are_deduplicated_in_order(client):
    data = preview(client, body(notifyChannels=["email", "push", "email"]))
    assert data["channels"] == ["email", "push"]


def test_internal_note_and_confirmed_are_accepted(client):
    data = preview(client, body(internalNote="Echipa vine la 7:30.", confirmed=True))
    assert data["affectedCount"] == 0


# ---------- amprenta impactului ----------


def test_impact_token_is_stable(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    assert preview(client)["impactToken"] == preview(client)["impactToken"]


def test_impact_token_changes_with_the_impact(client, db):
    before = preview(client)["impactToken"]
    booking = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    with_booking = preview(client)["impactToken"]
    assert with_booking != before
    booking.status = BookingStatus.CANCELLED
    db.commit()
    assert preview(client)["impactToken"] == before
    other_interval = preview(client, body(endTime=at(8, 13)))["impactToken"]
    assert other_interval != before


def test_impact_token_is_signed(client, db):
    """Fără cheia serverului amprenta nu poate fi calculată (HMAC, nu hash)."""
    token = preview(client)["impactToken"]
    start, end = datetime(2030, 1, 8, 8), datetime(2030, 1, 8, 14)
    assert token == impact_token(TEREN, start, end, [])
    count, _, signature = token.partition(".")
    assert count == "0"  # câte rezervări sunt afectate
    assert len(signature) == 43  # SHA-256, base64url fără „=”


def test_impact_token_starts_with_the_affected_count(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 10))
    assert preview(client)["impactToken"].startswith("2.")


# ---------- nu modifică nimic ----------


def test_preview_changes_nothing(client, db):
    booking = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    waiting(db, DARIA)
    preview(client)
    db.expire_all()
    assert db.get(Booking, booking.id).status == BookingStatus.CONFIRMED
    for model in (Incident, BlockedSlot, Notification, AuditLogEntry):
        assert db.scalar(select(func.count()).select_from(model)) == 0
    assert (
        db.scalar(
            select(func.count()).where(WaitlistEntry.status == WaitlistStatus.ACTIVE)
        )
        == 1
    )


# ---------- suprapuneri ----------


def test_overlapping_closure_is_rejected(client, db):
    incident = closure(db, datetime(2030, 1, 8, 12), datetime(2030, 1, 8, 16))
    response = post(client)
    assert response.status_code == 409
    problem = response.json()
    assert problem["code"] == "INCIDENT_OVERLAP"
    assert f"INC-{incident.id}" in problem["detail"]


def test_adjacent_or_other_facility_closure_is_fine(client, db):
    closure(db, datetime(2030, 1, 8, 14), datetime(2030, 1, 8, 16))
    closure(db, datetime(2030, 1, 8, 8), datetime(2030, 1, 8, 14), facility=SALA)
    assert post(client).status_code == 200


def test_legacy_maintenance_block_also_counts(client, db):
    db.add(
        BlockedSlot(
            facility_id=TEREN,
            start_time=datetime(2030, 1, 8, 10),
            end_time=datetime(2030, 1, 8, 11),
            reason=BlockReason.CLEANING,
            created_by_user_id=ADMIN,
        )
    )
    db.commit()
    response = post(client)
    assert response.status_code == 409
    assert response.json()["code"] == "INCIDENT_OVERLAP"


def test_university_activity_does_not_stop_a_closure(client):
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
    assert post(client).status_code == 200


# ---------- validare ----------


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2030-01-08T08:30:00+02:00", at(8, 14)),  # nu e la oră fixă
        (at(8, 8), "2030-01-08T14:00:30+02:00"),
        (at(8, 14), at(8, 8)),  # sfârșit înainte de început
        (at(8, 8), at(8, 8)),
        (at(6, 8), at(6, 20)),  # deja încheiat
        (at(7, 8), at(7, 12)),  # începe în ora trecută
        (at(8, 8), at(15, 9)),  # peste 7 zile
    ],
)
def test_invalid_interval(client, start, end):
    response = post(client, body(startTime=start, endTime=end))
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TIME_RANGE"


def test_exactly_seven_days_is_allowed(client):
    data = preview(client, body(startTime=at(8, 8), endTime=at(15, 8)))
    assert data["durationHours"] == 168


def test_block_starting_now_is_allowed(client):
    assert preview(client, body(startTime=at(7, 9), endTime=at(7, 10)))


def test_time_zone_is_converted(client):
    """10:00 UTC = 12:00 la București (iarna)."""
    data = preview(
        client,
        body(startTime="2030-01-08T10:00:00Z", endTime="2030-01-08T12:00:00Z"),
    )
    assert data["startTime"] == "2030-01-08T12:00:00+02:00"


def test_unknown_facility_is_404(client):
    response = post(client, body(facilityId=999))
    assert response.status_code == 404


@pytest.mark.parametrize(
    "overrides",
    [
        {"publicReason": "abc"},
        {"publicReason": "    x    "},
        {"publicReason": "x" * 301},
        {"internalNote": "x" * 501},
        {"type": "flood"},
        {"facilityId": 0},
        {"notifyChannels": ["fax"]},
        {"notifyChannels": ["sms", "push", "email", "in_app", "sms"]},
        {"startTime": "mâine"},
    ],
)
def test_invalid_body_is_400(client, overrides):
    response = post(client, body(**overrides))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("field", ["facilityId", "type", "startTime", "publicReason"])
def test_required_fields(client, field):
    payload = body()
    del payload[field]
    assert post(client, payload).status_code == 400


# ---------- acces ----------


@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins(client, user):
    assert post(client, user=user).status_code == 403


def test_requires_authentication(client):
    assert client.post(URL, json=body()).status_code == 401
