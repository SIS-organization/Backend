"""KAN-78: lista închiderilor (`GET /admin/incidents`) și istoricul unei închideri
(`GET /admin/incidents/{id}/log`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
"""

from datetime import datetime

import pytest

from app.models import Incident, IncidentStatus, IncidentType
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


def block(client, day=8, start=8, end=14, end_day=None, facility=TEREN) -> dict:
    """O închidere aplicată prin API (implicit Teren, 8 ianuarie, 08–14)."""
    response = client.post(
        URL,
        json={
            "facilityId": facility,
            "type": "repair",
            "startTime": at(day, start),
            "endTime": at(end_day or day, end),
            "publicReason": "Reparație la gazon",
            "confirmed": True,
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 201, response.text
    return response.json()


def past_closure(db, day=6, facility=TEREN) -> Incident:
    """O închidere încheiată (inserată direct; prin API nu se poate în trecut)."""
    incident = Incident(
        facility_id=facility,
        type=IncidentType.MAINTENANCE,
        public_reason="Mentenanță programată",
        start_time=datetime(2030, 1, day, 8),
        end_time=datetime(2030, 1, day, 12),
        created_by_user_id=ADMIN,
    )
    db.add(incident)
    db.commit()
    return incident


def listing(client, **params) -> dict:
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    return response.json()


def codes(data: dict) -> list[str]:
    return [item["code"] for item in data["items"]]


# ---------- lista ----------


def test_default_is_today(client, db):
    today = block(client, day=7, start=10, end=12)
    block(client, day=8)  # mâine
    data = listing(client)
    assert codes(data) == [today["code"]]
    assert data["items"][0] == today
    assert (data["page"], data["pageSize"], data["totalItems"], data["totalPages"]) == (
        1,
        20,
        1,
        1,
    )


def test_one_day_and_a_range(client):
    first = block(client, day=8)
    second = block(client, day=10)
    block(client, day=12)
    assert codes(listing(client, **{"from": "2030-01-08"})) == [first["code"]]
    assert codes(listing(client, **{"from": "2030-01-08", "to": "2030-01-10"})) == [
        first["code"],
        second["code"],
    ]


def test_to_without_from_starts_today(client):
    first = block(client, day=7, start=10, end=12)
    second = block(client, day=9)
    assert codes(listing(client, to="2030-01-09")) == [first["code"], second["code"]]


def test_multi_day_closure_appears_on_each_day(client):
    long = block(client, day=8, start=18, end=10, end_day=10)
    for day in ("2030-01-08", "2030-01-09", "2030-01-10"):
        assert codes(listing(client, **{"from": day})) == [long["code"]]
    assert listing(client, **{"from": "2030-01-11"})["items"] == []


def test_ending_at_midnight_is_not_on_the_next_day(client):
    block(client, day=8, start=20, end=0, end_day=9)
    assert listing(client, **{"from": "2030-01-09"})["items"] == []


def test_ordered_by_start(client):
    late = block(client, day=8, start=16, end=18)
    early = block(client, day=8, start=8, end=10, facility=SALA)
    assert codes(listing(client, **{"from": "2030-01-08"})) == [
        early["code"],
        late["code"],
    ]


def test_filter_by_facility(client):
    block(client, day=8)
    sala = block(client, day=8, facility=SALA)
    data = listing(client, **{"from": "2030-01-08", "facilityId": SALA})
    assert codes(data) == [sala["code"]]


def test_filter_by_status(client, db):
    active = block(client, day=7, start=10, end=14)
    reopened = block(client, day=7, start=14, end=18, facility=SALA)
    response = client.post(
        f"{URL}/{reopened['id']}/reopen",
        json={"reopenFrom": at(7, 15), "safetyConfirmed": True},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    ended = past_closure(db, day=7)
    ended.end_time = datetime(2030, 1, 7, 9)  # azi 08–09: încheiată la 09:00 (acum)
    db.commit()

    day = {"from": "2030-01-07"}
    assert codes(listing(client, status="active", **day)) == [active["code"]]
    assert codes(listing(client, status="reopened_early", **day)) == [reopened["code"]]
    assert codes(listing(client, status="closed", **day)) == [ended.code]
    everything = listing(client, **day)
    assert codes(everything) == [ended.code, active["code"], reopened["code"]]
    statuses = [item["status"] for item in everything["items"]]
    assert statuses == ["closed", "active", "reopened_early"]


def test_reopened_closure_ends_at_the_reopening(client):
    incident = block(client, day=8, start=8, end=10, end_day=10)  # 8 ian 08 – 10 ian 10
    response = client.post(
        f"{URL}/{incident['id']}/reopen",
        json={"reopenFrom": at(8, 12), "safetyConfirmed": True},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    assert codes(listing(client, **{"from": "2030-01-08"})) == [incident["code"]]
    assert listing(client, **{"from": "2030-01-09"})["items"] == []


def test_pagination(client):
    created = [block(client, day=8, start=h, end=h + 1) for h in (8, 10, 12, 14, 16)]
    data = listing(client, **{"from": "2030-01-08", "page": 2, "pageSize": 2})
    assert codes(data) == [created[2]["code"], created[3]["code"]]
    assert (data["totalItems"], data["totalPages"]) == (5, 3)
    assert (
        listing(client, **{"from": "2030-01-08", "page": 4, "pageSize": 2})["items"]
        == []
    )


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2030-01-10", "to": "2030-01-08"},
        {"to": "2030-01-01"},  # înaintea zilei de azi (implicit `from`)
        {"from": "8 ianuarie"},
        {"status": "open"},
        {"facilityId": 0},
        {"page": 0},
        {"pageSize": 101},
    ],
)
def test_invalid_filters_are_400(client, params):
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


# ---------- istoricul unei închideri ----------


def test_log_tells_the_story_in_order(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 12))
    incident = block(client)
    response = client.post(
        f"{URL}/{incident['id']}/reopen",
        json={"reopenFrom": at(8, 11), "safetyConfirmed": True},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200
    response = client.get(f"{URL}/{incident['id']}/log", headers=headers(ADMIN))
    assert response.status_code == 200
    log = response.json()
    assert [e["type"] for e in log] == [
        "booking_cancelled",
        "quota_refunded",
        "booking_cancelled",
        "notification_sent",
        "notification_sent",
        "maintenance_closure",
        "notification_sent",  # Elena: ora 12 s-a redeschis
        "facility_reopened",
    ]
    closure = log[5]
    assert closure["reference"] == incident["code"]
    assert closure["actor"] == {
        "id": ADMIN,
        "name": "Administrator Baza Sportiva",
        "role": "administrator",
    }
    assert closure["occurredAt"] == "2030-01-07T09:00:00+02:00"
    assert log[3]["actor"] is None  # notificările le trimite sistemul


def test_log_contains_only_this_incident(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 9))
    first = block(client)
    second = block(client, day=9)
    log = client.get(f"{URL}/{second['id']}/log", headers=headers(ADMIN)).json()
    assert [e["type"] for e in log] == ["maintenance_closure"]
    assert all(e["reference"] != first["code"] for e in log)


def test_log_of_unknown_incident_is_404(client):
    response = client.get(f"{URL}/999/log", headers=headers(ADMIN))
    assert response.status_code == 404


# ---------- acces ----------


@pytest.mark.parametrize("user", [ANDREI, DARIA, ELENA, VLAD])
def test_only_admins(client, user):
    incident = block(client)
    assert client.get(URL, headers=headers(user)).status_code == 403
    log = client.get(f"{URL}/{incident['id']}/log", headers=headers(user))
    assert log.status_code == 403


def test_requires_authentication(client):
    incident = block(client)
    assert client.get(URL).status_code == 401
    assert client.get(f"{URL}/{incident['id']}/log").status_code == 401


def test_stored_status_is_not_changed_by_listing(client, db):
    ended = past_closure(db)
    listing(client, **{"from": "2030-01-06"})
    db.refresh(ended)
    assert ended.status == IncidentStatus.ACTIVE  # „closed” este doar afișat
