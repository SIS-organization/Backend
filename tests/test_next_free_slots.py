"""KAN-27: `GET /facilities/{id}/next-free-slots` – următoarele intervale libere.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest). Programul
facilităților din seed este 08:00–21:00; Bazinul are 4 culoare.
"""

from datetime import datetime

import pytest

from app.models import BlockedSlot, BlockReason, Facility
from tests.conftest import (
    ADMIN,
    ANDREI,
    BAZIN,
    DARIA,
    FITNESS,
    TEREN,
    headers,
    make_booking,
)


def free(client, facility=TEREN, user=ANDREI, **params):
    return client.get(
        f"/v1/facilities/{facility}/next-free-slots",
        params=params,
        headers=headers(user),
    )


def starts(client, **kwargs) -> list[str]:
    response = free(client, **kwargs)
    assert response.status_code == 200, response.text
    return [s["startTime"][11:16] for s in response.json()]


def block(db, facility, start: datetime, end: datetime, reason=BlockReason.REPAIR):
    db.add(
        BlockedSlot(
            facility_id=facility,
            created_by_user_id=ADMIN,
            start_time=start,
            end_time=end,
            reason=reason,
        )
    )
    db.commit()


def test_five_slots_from_the_current_hour(client):
    response = free(client)
    assert response.status_code == 200
    assert response.json()[0] == {
        "startTime": "2030-01-07T09:00:00+02:00",
        "endTime": "2030-01-07T10:00:00+02:00",
    }
    assert starts(client) == ["09:00", "10:00", "11:00", "12:00", "13:00"]


def test_limit(client):
    assert starts(client, limit=2) == ["09:00", "10:00"]
    assert len(free(client, limit=20).json()) == 20


@pytest.mark.parametrize("limit", [0, 21, "x"])
def test_invalid_limit(client, limit):
    response = free(client, limit=limit)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_booked_and_blocked_hours_are_skipped(client, db):
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 7, 10))
    block(db, TEREN, datetime(2030, 1, 7, 11), datetime(2030, 1, 7, 13))
    block(
        db,
        TEREN,
        datetime(2030, 1, 7, 14),
        datetime(2030, 1, 7, 15),
        BlockReason.UNIVERSITY_COURSE,
    )
    assert starts(client) == ["09:00", "13:00", "15:00", "16:00", "17:00"]


def test_slots_continue_on_the_next_days(client, db):
    block(db, TEREN, datetime(2030, 1, 7, 8), datetime(2030, 1, 7, 21))
    data = free(client, limit=2).json()
    assert [s["startTime"] for s in data] == [
        "2030-01-08T08:00:00+02:00",
        "2030-01-08T09:00:00+02:00",
    ]


def test_own_booking_is_skipped_but_free_lanes_stay_for_others(client, db):
    make_booking(db, ANDREI, BAZIN, datetime(2030, 1, 7, 9))
    # Bazinul are 4 culoare: intervalul rămâne liber pentru alții, dar nu și
    # pentru cine l-a rezervat deja.
    assert starts(client, facility=BAZIN, limit=2) == ["10:00", "11:00"]
    assert starts(client, facility=BAZIN, user=DARIA, limit=2) == ["09:00", "10:00"]


def test_facility_hours_are_respected(client, db):
    facility = db.get(Facility, FITNESS)
    facility.opening_time = datetime(2030, 1, 1, 10).time()
    facility.closing_time = datetime(2030, 1, 1, 12).time()
    db.commit()
    data = free(client, facility=FITNESS, limit=3).json()
    assert [s["startTime"] for s in data] == [
        "2030-01-07T10:00:00+02:00",
        "2030-01-07T11:00:00+02:00",
        "2030-01-08T10:00:00+02:00",
    ]


def test_nothing_free_in_the_next_14_days(client, db):
    block(db, TEREN, datetime(2030, 1, 7, 0), datetime(2030, 1, 22, 0))
    assert free(client).json() == []


def test_deactivated_facility_has_no_free_slots(client, db):
    db.get(Facility, TEREN).is_active = False
    db.commit()
    assert free(client).json() == []


def test_matches_the_catalog_card(client):
    card = client.get("/v1/facilities", headers=headers(ANDREI)).json()["items"][0]
    assert free(client, limit=1).json() == [card["nextFreeSlot"]]


@pytest.mark.parametrize(("facility", "status"), [(999, 404), (0, 400), ("x", 400)])
def test_unknown_or_invalid_facility(client, facility, status):
    assert free(client, facility=facility).status_code == status


def test_requires_authentication(client):
    response = client.get(f"/v1/facilities/{TEREN}/next-free-slots")
    assert response.status_code == 401
