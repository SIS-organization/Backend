"""KAN-55: activitățile universității (`/admin/activities`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
"""

from datetime import date, datetime

import pytest
from sqlalchemy import func, select

from app.models import (
    ActivityStatus,
    ActivityType,
    AuditLogEntry,
    BlockedSlot,
    BlockReason,
    Booking,
    BookingStatus,
    Notification,
    NotificationCategory,
    RecurrenceFrequency,
    UniversityActivity,
)
from app.models.enums import CancellationSource
from tests.conftest import ADMIN, ANDREI, DARIA, SALA, TEREN, headers, make_booking

URL = "/v1/admin/activities"


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def body(**overrides) -> dict:
    """O activitate validă: marți 8 ianuarie 2030, 10:00–12:00, Sala de sport."""
    return {
        "name": "Curs de baschet",
        "type": "course",
        "facilityId": SALA,
        "organizer": "FEFS · Secretariat",
        "startTime": at(8, 10),
        "endTime": at(8, 12),
        "recurrence": {"frequency": "none", "until": None},
        "calendarMessage": "Sală rezervată pentru curs.",
        **overrides,
    }


def weekly(until: str, **overrides) -> dict:
    return body(recurrence={"frequency": "weekly", "until": until}, **overrides)


def create(client, user=ADMIN, **overrides):
    return client.post(URL, json=body(**overrides), headers=headers(user))


def created(client, payload: dict | None = None) -> dict:
    response = client.post(URL, json=payload or body(), headers=headers(ADMIN))
    assert response.status_code == 201, response.text
    return response.json()


def preview(client, payload: dict | None = None, **params):
    response = client.post(
        f"{URL}/preview", json=payload or body(), params=params, headers=headers(ADMIN)
    )
    assert response.status_code == 200, response.text
    return response.json()


def book(client, user=ANDREI, facility=SALA, day=8, hour=10):
    return client.post(
        "/v1/bookings",
        json={
            "facilityId": facility,
            "startTime": at(day, hour),
            "endTime": at(day, hour + 1),
        },
        headers=headers(user),
    )


def slots(db, activity_id: int) -> list[tuple[datetime, datetime]]:
    db.expire_all()
    rows = db.scalars(
        select(BlockedSlot)
        .where(BlockedSlot.activity_id == activity_id)
        .order_by(BlockedSlot.start_time)
    )
    return [(s.start_time, s.end_time) for s in rows]


def audit_types(db) -> list[str]:
    db.expire_all()
    return [
        e.type.value
        for e in db.scalars(select(AuditLogEntry).order_by(AuditLogEntry.id))
    ]


def insert_activity(
    db, start: datetime, end: datetime, **overrides
) -> UniversityActivity:
    """O activitate scrisă direct (ex. una deja începută), cu apariția ei."""
    activity = UniversityActivity(
        name="Antrenament lot",
        type=ActivityType.EVENT,
        facility_id=SALA,
        organizer="Clubul sportiv",
        start_time=start,
        end_time=end,
        created_by_user_id=ADMIN,
        **overrides,
    )
    db.add(activity)
    db.flush()
    db.add(
        BlockedSlot(
            facility_id=SALA,
            created_by_user_id=ADMIN,
            start_time=start,
            end_time=end,
            reason=BlockReason.UNIVERSITY_EVENT,
            activity_id=activity.id,
        )
    )
    db.commit()
    return activity


# ======================= creare =======================


def test_create_publishes_the_activity(client, db):
    response = create(client)
    assert response.status_code == 201, response.text
    activity = response.json()
    assert response.headers["location"] == f"/v1/admin/activities/{activity['id']}"
    assert activity["code"] == f"ACT-{activity['id']}"
    assert activity["name"] == "Curs de baschet"
    assert activity["type"] == "course"
    assert activity["facilityId"] == SALA
    assert (activity["startTime"], activity["endTime"]) == (at(8, 10), at(8, 12))
    assert activity["recurrence"] == {"frequency": "none", "until": None}
    assert activity["calendarMessage"] == "Sală rezervată pentru curs."
    assert activity["status"] == "published"
    assert activity["createdBy"] == ADMIN
    assert slots(db, activity["id"]) == [
        (datetime(2030, 1, 8, 10), datetime(2030, 1, 8, 12))
    ]


def test_the_activity_interval_can_no_longer_be_booked(client):
    """Criteriul din Jira: intervalul unei activități nu mai poate fi rezervat."""
    created(client)
    for hour in (10, 11):
        response = book(client, hour=hour)
        assert response.status_code == 409
        assert response.json()["code"] == "SLOT_BLOCKED_BY_UNIVERSITY_ACTIVITY"
    # imediat după activitate, sala e din nou liberă
    assert book(client, hour=12).status_code == 201
    # nici lista de așteptare nu acceptă intervalul
    waitlist = client.post(
        "/v1/waitlist",
        json={"facilityId": SALA, "startTime": at(8, 10), "endTime": at(8, 11)},
        headers=headers(DARIA),
    )
    assert waitlist.status_code == 409


@pytest.mark.parametrize(
    ("activity_type", "status"),
    [("course", "university_course"), ("event", "university_event")],
)
def test_public_calendar_shows_the_activity(client, activity_type, status):
    created(client, body(type=activity_type))
    response = client.get(
        f"/v1/facilities/{SALA}/availability",
        params={"from": "2030-01-08", "to": "2030-01-08"},
        headers=headers(ANDREI),
    )
    cells = {c["startTime"]: c for c in response.json()["days"][0]["slots"]}
    assert cells[at(8, 10)]["status"] == status
    assert cells[at(8, 11)]["bookable"] is False
    assert cells[at(8, 12)]["status"] == "free"


def test_weekly_activity_blocks_every_occurrence(client, db):
    activity = created(client, weekly("2030-01-29"))
    assert activity["recurrence"] == {"frequency": "weekly", "until": "2030-01-29"}
    assert [start.day for start, _ in slots(db, activity["id"])] == [8, 15, 22, 29]
    assert book(client, day=22).json()["code"] == "SLOT_BLOCKED_BY_UNIVERSITY_ACTIVITY"
    # în zilele dintre apariții, sala rămâne liberă
    assert book(client, day=9).status_code == 201


def test_until_not_on_the_same_weekday_stops_at_the_last_full_week(client, db):
    activity = created(client, weekly("2030-01-27"))
    assert [start.day for start, _ in slots(db, activity["id"])] == [8, 15, 22]


def test_creation_is_logged(client, db):
    activity = created(client)
    entry = db.scalars(select(AuditLogEntry)).one()
    assert entry.type.value == "activity_created"
    assert entry.actor_user_id == ADMIN
    assert entry.reference == activity["code"]
    assert entry.activity_id == activity["id"]
    assert entry.result == "Publicată"
    assert entry.description.startswith("Curs de baschet · Sală de sport · 08.01.2030")


def test_names_are_trimmed_and_an_empty_message_is_stored_as_none(client):
    activity = created(client, body(name="  Curs  ", calendarMessage="   "))
    assert activity["name"] == "Curs"
    assert activity["calendarMessage"] is None


# ======================= validare =======================


@pytest.mark.parametrize(
    "overrides",
    [
        {"startTime": "2030-01-08T10:30:00+02:00"},  # nu la oră fixă
        {"endTime": at(9, 12)},  # altă zi
        {"endTime": at(8, 10)},  # interval gol
        {"startTime": at(8, 7)},  # înainte de deschidere
        {"endTime": "2030-01-08T22:00:00+02:00"},  # după închidere
        {"startTime": at(7, 8), "endTime": at(7, 10)},  # a început deja
    ],
)
def test_invalid_interval_is_422(client, overrides):
    response = create(client, **overrides)
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TIME_RANGE"


@pytest.mark.parametrize(
    "recurrence",
    [
        {"frequency": "weekly", "until": None},  # fără ultima zi
        {"frequency": "weekly", "until": "2030-01-07"},  # înaintea primei apariții
        {"frequency": "weekly", "until": "2030-07-31"},  # peste 26 de săptămâni
    ],
)
def test_invalid_recurrence_is_422(client, recurrence):
    response = create(client, recurrence=recurrence)
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_RECURRENCE"


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": " ab "},
        {"name": "x" * 151},
        {"organizer": "  "},
        {"type": "seminar"},
        {"calendarMessage": "x" * 201},
        {"facilityId": 0},
        {"startTime": "mâine"},
        {"recurrence": {"frequency": "daily"}},
    ],
)
def test_invalid_body_is_400(client, overrides):
    response = create(client, **overrides)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_unknown_facility_is_404(client):
    assert create(client, facilityId=999).status_code == 404


# ======================= conflicte =======================


def test_overlapping_booking_needs_confirmation(client, db):
    booking = book(client).json()
    response = create(client)
    assert response.status_code == 409
    problem = response.json()
    assert problem["code"] == "ACTIVITY_CONFLICTS_WITH_BOOKINGS"
    assert problem["extensions"] == {"affectedBookings": 1}
    # nimic nu s-a schimbat
    assert db.scalar(select(func.count()).select_from(UniversityActivity)) == 0
    assert db.get(Booking, booking["id"]).status == BookingStatus.CONFIRMED


def test_preview_lists_affected_bookings_without_changing_anything(client, db):
    booking = book(client).json()
    result = preview(client)
    assert result["available"] is False
    assert result["message"] == "1 rezervare afectată"
    assert [b["code"] for b in result["affectedBookings"]] == [booking["code"]]
    assert result["affectedBookings"][0]["user"]["name"] == "Andrei Munteanu"
    assert result["overlappingActivities"] == []
    assert db.scalar(select(func.count()).select_from(UniversityActivity)) == 0
    assert db.scalar(select(func.count()).select_from(BlockedSlot)) == 0
    assert audit_types(db) == ["reservation_confirmed"]


def test_preview_of_a_free_interval(client):
    result = preview(client)
    assert result == {
        "available": True,
        "affectedBookings": [],
        "overlappingActivities": [],
        "message": "Interval disponibil · 0 rezervări afectate",
        "paymentsToRefund": 0,
        "refundTotal": {"amount": 0.0, "currency": "RON"},
    }


def test_resolve_conflicts_cancels_and_informs(client, db):
    booking = book(client).json()
    activity = created(client, body(resolveConflicts=True))

    db.expire_all()
    cancelled = db.get(Booking, booking["id"])
    assert cancelled.status == BookingStatus.CANCELLED
    assert cancelled.cancelled_by == CancellationSource.UNIVERSITY_ACTIVITY
    assert cancelled.cancel_reason == "Interval rezervat pentru „Curs de baschet”."
    # (confirmarea rezervării, KAN-49, este o altă notificare)
    notification = db.scalars(
        select(Notification).where(
            Notification.category == NotificationCategory.UNIVERSITY_ACTIVITY
        )
    ).one()
    assert notification.user_id == ANDREI
    assert notification.booking_id == booking["id"]
    assert "Curs de baschet" in notification.body

    entries = db.scalars(select(AuditLogEntry).order_by(AuditLogEntry.id)).all()
    by_type = {e.type.value: e for e in entries}
    assert by_type["booking_cancelled"].actor_user_id == ADMIN
    assert by_type["booking_cancelled"].result == "Anulată pentru o activitate USV"
    assert by_type["notification_sent"].target_user_id == ANDREI
    assert by_type["activity_created"].result == "Publicată · 1 rezervare anulată"
    assert by_type["activity_created"].activity_id == activity["id"]
    # titularul își vede rezervarea anulată, cu motivul
    mine = client.get(f"/v1/bookings/{booking['id']}", headers=headers(ANDREI)).json()
    assert (mine["status"], mine["cancelledBy"]) == ("cancelled", "university_activity")


def test_only_overlapping_bookings_are_cancelled(client, db):
    other_hour = book(client, hour=12).json()
    other_room = book(client, facility=TEREN).json()
    created(client, body(resolveConflicts=True))
    db.expire_all()
    assert db.get(Booking, other_hour["id"]).status == BookingStatus.CONFIRMED
    assert db.get(Booking, other_room["id"]).status == BookingStatus.CONFIRMED


def test_weekly_conflicts_count_every_occurrence(client):
    book(client, day=15)
    book(client, user=DARIA, day=29, hour=11)
    response = client.post(URL, json=weekly("2030-01-29"), headers=headers(ADMIN))
    assert response.json()["extensions"] == {"affectedBookings": 2}


def test_past_bookings_are_never_cancelled(client, db):
    past = make_booking(db, facility_id=SALA, start=datetime(2030, 1, 7, 8))
    activity = insert_activity(db, datetime(2030, 1, 7, 8), datetime(2030, 1, 7, 10))
    response = client.put(
        f"{URL}/{activity.id}",
        json=body(
            name="Antrenament lot",
            type="event",
            organizer="Clubul sportiv",
            startTime=at(7, 8),
            endTime=at(7, 11),
            resolveConflicts=True,
        ),
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    db.expire_all()
    assert db.get(Booking, past.id).status == BookingStatus.CONFIRMED


def test_overlapping_activity_is_409(client):
    first = created(client)
    second = body(name="Eveniment", startTime=at(8, 11), endTime=at(8, 13))
    response = client.post(URL, json=second, headers=headers(ADMIN))
    assert response.status_code == 409
    assert response.json()["code"] == "ACTIVITY_OVERLAPS_ACTIVITY"
    result = preview(client, second)
    assert result["available"] is False
    assert [a["id"] for a in result["overlappingActivities"]] == [first["id"]]
    assert result["message"] == "Intervalul se suprapune cu o altă activitate USV."
    # imediat după: permis
    created(client, body(name="Eveniment", startTime=at(8, 12), endTime=at(8, 14)))


def test_maintenance_block_is_409(client, db):
    db.add(
        BlockedSlot(
            facility_id=SALA,
            created_by_user_id=ADMIN,
            start_time=datetime(2030, 1, 8, 11),
            end_time=datetime(2030, 1, 8, 15),
            reason=BlockReason.REPAIR,
        )
    )
    db.commit()
    assert create(client).json()["code"] == "ACTIVITY_OVERLAPS_ACTIVITY"
    assert (
        preview(client)["message"]
        == "Intervalul se suprapune cu o blocare de mentenanță."
    )
    # o confirmare nu poate trece peste o blocare
    assert create(client, resolveConflicts=True).status_code == 409


# ======================= citire =======================


def test_get_and_404(client):
    activity = created(client)
    response = client.get(f"{URL}/{activity['id']}", headers=headers(ADMIN))
    assert response.json() == activity
    assert client.get(f"{URL}/999", headers=headers(ADMIN)).status_code == 404
    assert client.get(f"{URL}/abc", headers=headers(ADMIN)).status_code == 400


def test_list_filters_and_pagination(client):
    a = created(client)  # 8 ianuarie, Sală, curs
    b = created(
        client,
        weekly(
            "2030-01-22", name="Antrenament", startTime=at(9, 10), endTime=at(9, 11)
        ),
    )
    c = created(
        client,
        body(
            name="Gală",
            type="event",
            facilityId=TEREN,
            startTime=at(20, 18),
            endTime=at(20, 20),
        ),
    )

    def ids(**params):
        response = client.get(URL, params=params, headers=headers(ADMIN))
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert ids() == [a["id"], b["id"], c["id"]]
    assert ids(**{"from": "2030-01-10", "to": "2030-01-16"}) == [b["id"]]  # seria 9–23
    assert ids(**{"from": "2030-01-20"}) == [b["id"], c["id"]]
    assert ids(**{"from": "2030-01-21"}) == [b["id"]]  # gala a fost pe 20
    assert ids(to="2030-01-08") == [a["id"]]
    assert ids(type="event") == [c["id"]]
    assert ids(facilityId=TEREN) == [c["id"]]
    page = client.get(
        URL, params={"pageSize": 2, "page": 2}, headers=headers(ADMIN)
    ).json()
    assert [item["id"] for item in page["items"]] == [c["id"]]
    assert (page["totalItems"], page["totalPages"]) == (3, 2)


def test_list_with_reversed_range_is_400(client):
    response = client.get(
        URL, params={"from": "2030-01-10", "to": "2030-01-09"}, headers=headers(ADMIN)
    )
    assert response.status_code == 400


# ======================= editare =======================


def test_update_moves_the_blocked_interval(client, db):
    activity = created(client)
    response = client.put(
        f"{URL}/{activity['id']}",
        json=body(name="Curs mutat", startTime=at(8, 14), endTime=at(8, 16)),
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Curs mutat"
    assert slots(db, activity["id"]) == [
        (datetime(2030, 1, 8, 14), datetime(2030, 1, 8, 16))
    ]
    assert book(client, hour=10).status_code == 201  # vechiul interval s-a eliberat
    assert book(client, hour=14).json()["code"] == "SLOT_BLOCKED_BY_UNIVERSITY_ACTIVITY"
    assert audit_types(db)[-2:] == ["activity_updated", "reservation_confirmed"]


def test_update_checks_conflicts_like_create(client, db):
    activity = created(client)
    booking = book(client, hour=14).json()
    moved = body(startTime=at(8, 14), endTime=at(8, 16))
    response = client.put(f"{URL}/{activity['id']}", json=moved, headers=headers(ADMIN))
    assert response.json()["code"] == "ACTIVITY_CONFLICTS_WITH_BOOKINGS"
    # nimic nu s-a schimbat
    assert slots(db, activity["id"]) == [
        (datetime(2030, 1, 8, 10), datetime(2030, 1, 8, 12))
    ]
    # previzualizarea la editare nu vede activitatea ca suprapusă cu ea însăși
    result = preview(client, moved, activityId=activity["id"])
    assert result["overlappingActivities"] == []
    assert [b["id"] for b in result["affectedBookings"]] == [booking["id"]]

    moved["resolveConflicts"] = True
    assert (
        client.put(
            f"{URL}/{activity['id']}", json=moved, headers=headers(ADMIN)
        ).status_code
        == 200
    )
    db.expire_all()
    assert db.get(Booking, booking["id"]).status == BookingStatus.CANCELLED


def test_preview_without_activity_id_sees_the_activity_itself(client):
    activity = created(client)
    result = preview(client)
    assert [a["id"] for a in result["overlappingActivities"]] == [activity["id"]]
    assert preview(client, activityId=activity["id"])["available"] is True


def test_started_activity_can_only_change_details_and_end(client, db):
    activity = insert_activity(db, datetime(2030, 1, 7, 8), datetime(2030, 1, 7, 10))
    same_start = body(
        name="Antrenament prelungit",
        type="event",
        organizer="Clubul sportiv",
        startTime=at(7, 8),
        endTime=at(7, 11),
    )
    response = client.put(
        f"{URL}/{activity.id}", json=same_start, headers=headers(ADMIN)
    )
    assert response.status_code == 200, response.text
    assert slots(db, activity.id) == [
        (datetime(2030, 1, 7, 8), datetime(2030, 1, 7, 11))
    ]

    for change in (
        {"startTime": at(7, 9)},
        {"facilityId": TEREN},
        {"recurrence": {"frequency": "weekly", "until": "2030-01-21"}},
    ):
        response = client.put(
            f"{URL}/{activity.id}",
            json={**same_start, **change},
            headers=headers(ADMIN),
        )
        assert response.status_code == 422
        assert response.json()["code"] == "ACTIVITY_ALREADY_STARTED"
    # la editare, și previzualizarea aplică regulile activității începute
    assert preview(client, same_start, activityId=activity.id)["available"] is True


def test_individually_cancelled_occurrence_stays_cancelled_after_an_edit(client, db):
    activity = created(client, weekly("2030-01-29"))
    client.delete(
        f"{URL}/{activity['id']}",
        params={"scope": "this_occurrence"},
        headers=headers(ADMIN),
    )
    response = client.put(
        f"{URL}/{activity['id']}",
        json=weekly("2030-01-29", name="Curs redenumit"),
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    assert [start.day for start, _ in slots(db, activity["id"])] == [15, 22, 29]


def test_cancelled_activity_cannot_be_edited(client):
    activity = created(client)
    client.delete(f"{URL}/{activity['id']}", headers=headers(ADMIN))
    response = client.put(
        f"{URL}/{activity['id']}", json=body(), headers=headers(ADMIN)
    )
    assert response.status_code == 409
    assert response.json()["code"] == "ACTIVITY_CANCELLED"
    assert (
        client.put(f"{URL}/999", json=body(), headers=headers(ADMIN)).status_code == 404
    )


# ======================= anulare =======================


def test_cancel_single_activity_frees_the_interval(client, db):
    activity = created(client)
    response = client.delete(f"{URL}/{activity['id']}", headers=headers(ADMIN))
    assert response.status_code == 204
    assert response.content == b""
    db.expire_all()
    stored = db.get(UniversityActivity, activity["id"])
    assert stored.status == ActivityStatus.CANCELLED
    assert stored.cancelled_at == datetime(2030, 1, 7, 9)
    assert slots(db, activity["id"]) == []
    assert book(client).status_code == 201
    entry = db.scalars(
        select(AuditLogEntry).where(AuditLogEntry.type == "activity_cancelled")
    ).one()
    assert (entry.actor_user_id, entry.result) == (ADMIN, "1 interval eliberat")


def test_cancel_one_occurrence_of_a_series(client, db):
    activity = created(client, weekly("2030-01-29"))
    client.delete(
        f"{URL}/{activity['id']}",
        params={"scope": "this_occurrence"},
        headers=headers(ADMIN),
    )
    assert [start.day for start, _ in slots(db, activity["id"])] == [15, 22, 29]
    db.expire_all()
    assert db.get(UniversityActivity, activity["id"]).status == ActivityStatus.PUBLISHED
    assert book(client).status_code == 201  # 8 ianuarie s-a eliberat


@pytest.mark.parametrize("scope", ["series", "this_and_following"])
def test_cancel_the_whole_series_keeps_the_running_occurrence(client, db, scope):
    activity = insert_activity(
        db,
        datetime(2030, 1, 7, 8),
        datetime(2030, 1, 7, 10),
        recurrence=RecurrenceFrequency.WEEKLY,
        recurrence_until=date(2030, 1, 21),
    )
    for day in (14, 21):
        db.add(
            BlockedSlot(
                facility_id=SALA,
                created_by_user_id=ADMIN,
                start_time=datetime(2030, 1, day, 8),
                end_time=datetime(2030, 1, day, 10),
                reason=BlockReason.UNIVERSITY_EVENT,
                activity_id=activity.id,
            )
        )
    db.commit()
    response = client.delete(
        f"{URL}/{activity.id}", params={"scope": scope}, headers=headers(ADMIN)
    )
    assert response.status_code == 204
    # apariția în desfășurare (azi, 08:00–10:00) rămâne; cele viitoare se eliberează
    assert slots(db, activity.id) == [
        (datetime(2030, 1, 7, 8), datetime(2030, 1, 7, 10))
    ]
    db.expire_all()
    assert db.get(UniversityActivity, activity.id).status == ActivityStatus.CANCELLED


def test_cancel_errors(client, db):
    activity = created(client)
    assert (
        client.delete(
            f"{URL}/{activity['id']}", params={"scope": "toate"}, headers=headers(ADMIN)
        ).status_code
        == 400
    )
    client.delete(f"{URL}/{activity['id']}", headers=headers(ADMIN))
    again = client.delete(f"{URL}/{activity['id']}", headers=headers(ADMIN))
    assert (again.status_code, again.json()["code"]) == (409, "ACTIVITY_CANCELLED")

    ended = insert_activity(db, datetime(2030, 1, 6, 10), datetime(2030, 1, 6, 12))
    response = client.delete(f"{URL}/{ended.id}", headers=headers(ADMIN))
    assert (response.status_code, response.json()["code"]) == (
        409,
        "ACTIVITY_ALREADY_ENDED",
    )
    assert client.delete(f"{URL}/999", headers=headers(ADMIN)).status_code == 404


# ======================= doar administratorii =======================


@pytest.mark.parametrize("user", [ANDREI, DARIA])
def test_students_cannot_touch_activities(client, db, user):
    assert create(client, user=user).status_code == 403
    assert client.get(URL, headers=headers(user)).status_code == 403
    assert db.scalar(select(func.count()).select_from(UniversityActivity)) == 0
