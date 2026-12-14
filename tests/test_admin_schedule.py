"""KAN-79: orarul universitar al zilei (`GET /admin/schedule`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
"""

from datetime import datetime

import pytest

from app.models import BlockedSlot, BlockReason, Facility, Incident, IncidentType
from tests.conftest import (
    ADMIN,
    ANDREI,
    BAZIN,
    ELENA,
    FITNESS,
    SALA,
    TEREN,
    VLAD,
    headers,
)

URL = "/v1/admin/schedule"


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def schedule(client, day="2030-01-08", **params) -> dict:
    response = client.get(URL, params={"date": day, **params}, headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    return response.json()


def activity(client, name="Educație fizică · anul I", kind="course", facility=SALA,
             day=8, start=10, end=12, organizer="FEFS") -> dict:  # fmt: skip
    response = client.post(
        "/v1/admin/activities",
        json={
            "name": name,
            "type": kind,
            "facilityId": facility,
            "organizer": organizer,
            "startTime": at(day, start),
            "endTime": at(day, end),
            "recurrence": {"frequency": "none", "until": None},
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 201, response.text
    return response.json()


def closure(client, kind="repair", facility=TEREN, day=8, start=14, end=16,
            end_day=None) -> dict:  # fmt: skip
    response = client.post(
        "/v1/admin/incidents",
        json={
            "facilityId": facility,
            "type": kind,
            "startTime": at(day, start),
            "endTime": at(end_day or day, end),
            "publicReason": "Lucrări la instalație",
            "confirmed": True,
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 201, response.text
    return response.json()


def cards(data: dict) -> dict[int, dict]:
    return {card["facilityId"]: card for card in data["facilities"]}


def hours(entry: dict) -> str:
    return f"{entry['startTime'][11:16]}–{entry['endTime'][11:16]}"


# ---------- ziua fără blocări ----------


def test_quiet_day(client):
    data = schedule(client)
    assert data["date"] == "2030-01-08"
    assert data["entries"] == []
    assert data["activeIncident"] is None
    assert [c["facilityId"] for c in data["facilities"]] == [
        TEREN,
        FITNESS,
        BAZIN,
        SALA,
    ]
    assert cards(data)[TEREN] == {
        "facilityId": TEREN,
        "name": "Teren",
        "status": "operational",
        "statusLabel": "În funcțiune",
        "note": "Fără blocări",
    }
    assert cards(data)[BAZIN]["note"] == "4 rezervări simultane"


# ---------- activitățile ----------


def test_course_row_and_card(client):
    course = activity(client)
    data = schedule(client)
    assert data["entries"] == [
        {
            "startTime": "2030-01-08T10:00:00+02:00",
            "endTime": "2030-01-08T12:00:00+02:00",
            "title": "Educație fizică · anul I",
            "facilityId": SALA,
            "facilityName": "Sală de sport",
            "source": "Curs universitar · FEFS",
            "blockType": "course",
            "activityId": course["id"],
            "incidentId": None,
        }
    ]
    assert cards(data)[SALA]["status"] == "university_activity"
    assert cards(data)[SALA]["statusLabel"] == "Activități USV"
    assert cards(data)[SALA]["note"] == "Curs · 10:00–12:00"
    assert cards(data)[TEREN]["status"] == "operational"


def test_event_and_several_activities(client):
    activity(client, name="Gală sportivă", kind="event", start=16, end=18,
             organizer="Rectorat")  # fmt: skip
    activity(client, start=10, end=12)
    data = schedule(client)
    assert [e["title"] for e in data["entries"]] == [
        "Educație fizică · anul I",
        "Gală sportivă",
    ]
    assert data["entries"][1]["source"] == "Eveniment USV · Rectorat"
    assert data["entries"][1]["blockType"] == "event"
    assert cards(data)[SALA]["note"] == "Curs · 10:00–12:00 (+1)"


def test_weekly_course_appears_on_each_week(client):
    response = client.post(
        "/v1/admin/activities",
        json={
            "name": "Baschet",
            "type": "course",
            "facilityId": SALA,
            "organizer": "FEFS",
            "startTime": at(8, 10),
            "endTime": at(8, 12),
            "recurrence": {"frequency": "weekly", "until": "2030-01-22"},
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 201, response.text
    for day in ("2030-01-08", "2030-01-15", "2030-01-22"):
        assert [e["title"] for e in schedule(client, day)["entries"]] == ["Baschet"]
    assert schedule(client, "2030-01-09")["entries"] == []


# ---------- închiderile de mentenanță ----------


def test_repair_row_card_and_active_incident(client):
    incident = closure(client)
    data = schedule(client)
    entry = data["entries"][0]
    assert entry["title"] == "Reparație"
    assert entry["source"] == f"Incident {incident['code']}"
    assert entry["blockType"] == "repair"
    assert entry["incidentId"] == incident["id"]
    assert entry["activityId"] is None
    assert hours(entry) == "14:00–16:00"
    card = cards(data)[TEREN]
    assert card["status"] == "under_maintenance"
    assert card["statusLabel"] == "Reparație activă"
    assert card["note"] == "8 ian. · 14:00–16:00"
    assert data["activeIncident"] == incident


@pytest.mark.parametrize(
    ("kind", "block_type", "label"),
    [
        ("repair", "repair", "Reparație activă"),
        ("equipment_failure", "repair", "Reparație activă"),
        ("urgent_cleaning", "maintenance", "Mentenanță programată"),
        ("scheduled_cleaning", "maintenance", "Mentenanță programată"),
        ("maintenance", "maintenance", "Mentenanță programată"),
    ],
)
def test_closure_kinds(client, kind, block_type, label):
    closure(client, kind=kind)
    data = schedule(client)
    assert data["entries"][0]["blockType"] == block_type
    assert cards(data)[TEREN]["statusLabel"] == label


def test_today_is_called_today(client):
    closure(client, day=7, start=10, end=12)
    assert (
        cards(schedule(client, "2030-01-07"))[TEREN]["note"] == "Astăzi · 10:00–12:00"
    )


def test_maintenance_wins_over_activity_on_the_card(client):
    activity(client, facility=TEREN, start=10, end=12)
    closure(client, start=14, end=16)
    data = schedule(client)
    assert cards(data)[TEREN]["status"] == "under_maintenance"
    assert [e["blockType"] for e in data["entries"]] == ["course", "repair"]


def test_multi_day_closure_is_cut_to_opening_hours(client):
    closure(client, day=8, start=18, end=10, end_day=10)
    assert [hours(e) for e in schedule(client, "2030-01-08")["entries"]] == [
        "18:00–21:00"
    ]
    assert [hours(e) for e in schedule(client, "2030-01-09")["entries"]] == [
        "08:00–21:00"
    ]
    assert [hours(e) for e in schedule(client, "2030-01-10")["entries"]] == [
        "08:00–10:00"
    ]


def test_night_only_part_is_not_shown(client):
    closure(client, day=8, start=20, end=8, end_day=9)
    assert [hours(e) for e in schedule(client)["entries"]] == ["20:00–21:00"]
    assert schedule(client, "2030-01-09")["entries"] == []


def test_reopened_closure_is_shortened_or_gone(client):
    shortened = closure(client, start=8, end=14)
    lifted = closure(client, facility=SALA, start=10, end=12)
    for incident, reopen_from in ((shortened, at(8, 11)), (lifted, at(8, 10))):
        response = client.post(
            f"/v1/admin/incidents/{incident['id']}/reopen",
            json={"reopenFrom": reopen_from, "safetyConfirmed": True},
            headers=headers(ADMIN),
        )
        assert response.status_code == 200, response.text
    data = schedule(client)
    assert [(e["facilityId"], hours(e)) for e in data["entries"]] == [
        (TEREN, "08:00–11:00")
    ]
    assert data["activeIncident"] is None  # ambele sunt „reopened_early”


def test_first_active_incident_is_shown(client):
    first = closure(client, facility=SALA, start=10, end=12)
    closure(client, facility=TEREN, start=14, end=16)
    assert schedule(client)["activeIncident"]["id"] == first["id"]


def test_finished_closure_is_not_the_active_incident(client, db):
    incident = Incident(
        facility_id=TEREN,
        type=IncidentType.MAINTENANCE,
        public_reason="Mentenanță programată",
        start_time=datetime(2030, 1, 7, 8),
        end_time=datetime(2030, 1, 7, 9),
        created_by_user_id=ADMIN,
    )
    db.add(incident)
    db.flush()
    db.add(
        BlockedSlot(
            facility_id=TEREN,
            created_by_user_id=ADMIN,
            start_time=incident.start_time,
            end_time=incident.end_time,
            reason=BlockReason.MAINTENANCE,
            incident_id=incident.id,
        )
    )
    db.commit()
    data = schedule(client, "2030-01-07")
    assert [hours(e) for e in data["entries"]] == ["08:00–09:00"]  # rămâne în orar
    assert data["activeIncident"] is None


def test_manual_block_without_source(client, db):
    db.add(
        BlockedSlot(
            facility_id=FITNESS,
            created_by_user_id=ADMIN,
            start_time=datetime(2030, 1, 8, 13),
            end_time=datetime(2030, 1, 8, 14),
            reason=BlockReason.CLEANING,
            description="Igienizare aparate",
        )
    )
    db.commit()
    entry = schedule(client)["entries"][0]
    assert entry["title"] == "Igienizare aparate"
    assert entry["source"] == "Blocare manuală"
    assert entry["blockType"] == "maintenance"
    assert entry["activityId"] is None and entry["incidentId"] is None


# ---------- filtrul pe facilitate și facilitățile închise ----------


def test_facility_filter_keeps_all_cards(client):
    activity(client)
    closure(client)
    data = schedule(client, facilityId=TEREN)
    assert [e["facilityId"] for e in data["entries"]] == [TEREN]
    assert len(data["facilities"]) == 4
    assert cards(data)[SALA]["status"] == "university_activity"


def test_inactive_facility_is_closed(client, db):
    facility = db.get(Facility, FITNESS)
    facility.is_active = False
    db.commit()
    try:
        card = cards(schedule(client))[FITNESS]
        assert card["status"] == "closed"
        assert card["statusLabel"] == "Închisă"
    finally:
        facility.is_active = True
        db.commit()


def test_unknown_facility_is_404(client):
    response = client.get(
        URL, params={"date": "2030-01-08", "facilityId": 999}, headers=headers(ADMIN)
    )
    assert response.status_code == 404


def test_schedule_changes_nothing(client, db):
    closure(client)
    before = db.query(BlockedSlot).count()
    schedule(client)
    assert db.query(BlockedSlot).count() == before


# ---------- validare și acces ----------


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"date": "8 ianuarie"},
        {"date": "2030-02-30"},
        {"date": "2030-01-08", "facilityId": 0},
    ],
)
def test_invalid_query_is_400(client, params):
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins(client, user):
    response = client.get(URL, params={"date": "2030-01-08"}, headers=headers(user))
    assert response.status_code == 403


def test_requires_authentication(client):
    assert client.get(URL, params={"date": "2030-01-08"}).status_code == 401
