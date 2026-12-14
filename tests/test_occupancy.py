"""KAN-112: gradul de ocupare (`GET /admin/reports/occupancy`).

Perioada din teste: luni 14 – duminică 20 ianuarie 2030 (7 zile). Programul
facilităților din seed: 08:00–21:00, deci 13 ore pe zi; Teren are capacitatea 1
(91 de ore-loc în săptămână), Bazinul 4.
"""

from datetime import datetime

import pytest

from app.models import BlockedSlot, BlockReason, Booking, BookingStatus
from tests.conftest import (
    ADMIN,
    ANDREI,
    BAZIN,
    DARIA,
    ELENA,
    TEREN,
    headers,
    make_booking,
)

URL = "/v1/admin/reports/occupancy"
WEEK = {"from": "2030-01-14", "to": "2030-01-20"}


def report(client, user=ADMIN, **params):
    return client.get(URL, params={**WEEK, **params}, headers=headers(user))


def facility(data, facility_id):
    return next(f for f in data["facilities"] if f["facilityId"] == facility_id)


def long_booking(db, user, facility_id, start, end, status=BookingStatus.CONFIRMED):
    db.add(
        Booking(
            user_id=user,
            facility_id=facility_id,
            start_time=start,
            end_time=end,
            status=status,
        )
    )
    db.commit()


def block(db, facility_id, start, end):
    db.add(
        BlockedSlot(
            facility_id=facility_id,
            created_by_user_id=ADMIN,
            start_time=start,
            end_time=end,
            reason=BlockReason.MAINTENANCE,
        )
    )
    db.commit()


def test_empty_week(client):
    response = report(client, facilityId=TEREN)
    assert response.status_code == 200, response.text
    data = response.json()
    teren = facility(data, TEREN)
    assert teren["totals"] == {
        "places": 91,
        "blocked": 0,
        "available": 91,
        "booked": 0,
        "free": 91,
        "rate": 0.0,
    }
    assert len(teren["days"]) == 7 and teren["days"][0]["weekday"] == 1
    assert [h["hour"] for h in teren["byHour"]][:2] == ["08:00", "09:00"]
    assert len(teren["byHour"]) == 13 and len(teren["heatmap"]) == 7 * 13
    assert data["overall"]["places"] == 91


def test_occupancy_counts_bookings_hours_and_capacity(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 14, 18))  # luni 18–19
    long_booking(db, DARIA, TEREN, datetime(2030, 1, 14, 19), datetime(2030, 1, 14, 21))
    make_booking(
        db, ELENA, TEREN, datetime(2030, 1, 16, 10), status=BookingStatus.COMPLETED
    )
    make_booking(
        db, ANDREI, TEREN, datetime(2030, 1, 15, 10), status=BookingStatus.CANCELLED
    )
    for user in (ANDREI, DARIA, ELENA):  # 3 din 4 culoare
        make_booking(db, user, BAZIN, datetime(2030, 1, 16, 10))

    data = report(client).json()
    teren = facility(data, TEREN)
    assert teren["totals"]["booked"] == 4  # 18, 19, 20 luni + 10 miercuri
    assert teren["totals"]["rate"] == round(4 * 100 / 91, 1)
    monday = teren["days"][0]
    assert (monday["date"], monday["booked"], monday["free"]) == ("2030-01-14", 3, 10)
    tuesday = teren["days"][1]
    assert tuesday["booked"] == 0  # rezervarea anulată nu contează

    bazin = facility(data, BAZIN)
    assert bazin["totals"]["places"] == 4 * 91
    cell = next(
        c for c in bazin["heatmap"] if c["weekday"] == 3 and c["hour"] == "10:00"
    )
    assert (cell["booked"], cell["available"], cell["rate"]) == (3, 4, 75.0)
    assert data["overall"]["booked"] == 4 + 3


def test_blocked_hours_are_not_available(client, db):
    block(db, TEREN, datetime(2030, 1, 15, 14), datetime(2030, 1, 15, 16))
    # O rezervare rămasă într-o oră blocată nu se numără (ora nu era disponibilă).
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 15, 14))
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 15, 16))

    teren = facility(report(client, facilityId=TEREN).json(), TEREN)
    assert teren["totals"]["blocked"] == 2
    assert teren["totals"]["available"] == 89
    assert teren["totals"]["booked"] == 1
    tuesday = teren["days"][1]
    assert (tuesday["blocked"], tuesday["available"], tuesday["booked"]) == (2, 11, 1)
    cell = next(
        c for c in teren["heatmap"] if c["weekday"] == 2 and c["hour"] == "14:00"
    )
    assert (cell["available"], cell["rate"]) == (0, None)


def test_only_the_period_counts(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 13, 18))  # duminica dinainte
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 21, 18))  # luni după
    make_booking(
        db, ANDREI, TEREN, datetime(2030, 1, 20, 20)
    )  # ultima oră din perioadă
    teren = facility(report(client, facilityId=TEREN).json(), TEREN)
    assert teren["totals"]["booked"] == 1
    assert teren["days"][-1]["booked"] == 1


def test_by_weekday_by_hour_and_the_busiest_and_quietest_slots(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 14, 18))
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 15, 18))
    teren = facility(report(client, facilityId=TEREN).json(), TEREN)
    evening = next(h for h in teren["byHour"] if h["hour"] == "18:00")
    assert (evening["booked"], evening["available"]) == (2, 7)
    monday = teren["byWeekday"][0]
    assert (monday["label"], monday["booked"], monday["available"]) == ("Luni", 1, 13)
    assert [(c["label"], c["hour"], c["rate"]) for c in teren["busiest"][:2]] == [
        ("Luni", "18:00", 100.0),
        ("Marți", "18:00", 100.0),
    ]
    assert all(c["rate"] == 0.0 for c in teren["quietest"])
    assert teren["quietest"][0]["hour"] == "08:00"


def test_a_longer_period_aggregates_the_same_weekday(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 14, 18))  # luni
    data = report(client, facilityId=TEREN, to="2030-01-27").json()  # 2 săptămâni
    cell = next(
        c
        for c in facility(data, TEREN)["heatmap"]
        if c["weekday"] == 1 and c["hour"] == "18:00"
    )
    assert (cell["booked"], cell["available"], cell["rate"]) == (1, 2, 50.0)


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2030-01-20", "to": "2030-01-14"},
        {"from": "2030-01-01", "to": "2030-04-30"},  # peste 92 de zile
        {"from": "ieri"},
    ],
)
def test_invalid_periods(client, params):
    response = client.get(URL, params={**WEEK, **params}, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_unknown_facility_and_access(client):
    assert report(client, facilityId=999).status_code == 404
    assert report(client, user=ANDREI).status_code == 403
    assert client.get(URL, params=WEEK).status_code == 401


def test_no_personal_data(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 14, 18))
    text = report(client).text
    assert "Andrei" not in text and "@" not in text
