"""KAN-108: evaluarea facilității după o rezervare încheiată.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00. Rezervările din 3 ianuarie sunt
încheiate; cele din 8 ianuarie sunt viitoare.
"""

from datetime import datetime

import pytest
from sqlalchemy import func, select

from app.models import BookingStatus, FacilityRating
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

PAST = datetime(2030, 1, 3, 10)


def rate(client, booking_id, score=5, comment=None, user=ANDREI):
    body = {"score": score} if comment is None else {"score": score, "comment": comment}
    return client.put(
        f"/v1/bookings/{booking_id}/rating", json=body, headers=headers(user)
    )


def finished(db, user=ANDREI, facility=TEREN, day=3, **kw):
    return make_booking(db, user, facility, datetime(2030, 1, day, 10), **kw)


def catalog_rating(client, facility_id):
    items = client.get("/v1/facilities", headers=headers(ANDREI)).json()["items"]
    return next(f["rating"] for f in items if f["id"] == facility_id)


# ---------- evaluarea ----------


def test_rating_a_finished_booking(client, db):
    booking = finished(db)
    response = rate(client, booking.id, 4, "  Teren bun, vestiare curate.  ")
    assert response.status_code == 201, response.text
    data = response.json()
    assert (data["bookingId"], data["facilityId"], data["score"]) == (
        booking.id,
        TEREN,
        4,
    )
    assert data["comment"] == "Teren bun, vestiare curate."
    assert data["createdAt"].endswith("+02:00")


def test_rating_again_changes_the_same_rating(client, db):
    booking = finished(db)
    rate(client, booking.id, 2, "Plasa era ruptă.")
    response = rate(client, booking.id, 4)
    assert response.status_code == 200
    assert (response.json()["score"], response.json()["comment"]) == (4, None)
    assert db.scalar(select(func.count()).select_from(FacilityRating)) == 1


def test_an_empty_comment_is_saved_as_no_comment(client, db):
    response = rate(client, finished(db).id, 5, "   ")
    assert response.json()["comment"] is None


def test_completed_status_bookings_can_be_rated(client, db):
    booking = finished(db, status=BookingStatus.COMPLETED)
    assert rate(client, booking.id).status_code == 201


def test_a_booking_that_has_not_ended_cannot_be_rated(client, db):
    running = make_booking(db, start=datetime(2030, 1, 7, 9))  # 09:00–10:00, acum
    future = make_booking(db, start=datetime(2030, 1, 8, 10))
    for booking in (running, future):
        response = rate(client, booking.id)
        assert response.status_code == 409
        assert response.json()["code"] == "BOOKING_NOT_FINISHED"
    assert response.json()["extensions"]["endTime"] == "2030-01-08T11:00:00+02:00"


def test_a_cancelled_booking_cannot_be_rated(client, db):
    booking = finished(db, status=BookingStatus.CANCELLED)
    response = rate(client, booking.id)
    assert response.status_code == 409
    assert response.json()["code"] == "BOOKING_CANCELLED"


@pytest.mark.parametrize("user", [DARIA, ADMIN])
def test_only_the_owner_can_rate(client, db, user):
    booking = finished(db)
    response = rate(client, booking.id, user=user)
    assert response.status_code == 403
    assert db.scalar(select(func.count()).select_from(FacilityRating)) == 0


def test_unknown_booking(client):
    assert rate(client, 999_999).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"score": 0},
        {"score": 6},
        {"score": "multe"},
        {},
        {"score": 3, "comment": "x" * 501},
    ],
)
def test_invalid_ratings(client, db, body):
    response = client.put(
        f"/v1/bookings/{finished(db).id}/rating", json=body, headers=headers(ANDREI)
    )
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_unauthenticated(client, db):
    booking = finished(db)
    assert (
        client.put(f"/v1/bookings/{booking.id}/rating", json={"score": 5}).status_code
        == 401
    )


# ---------- citire și retragere ----------


def test_get_and_delete_my_rating(client, db):
    booking = finished(db)
    url = f"/v1/bookings/{booking.id}/rating"
    assert client.get(url, headers=headers(ANDREI)).json()["code"] == "RATING_NOT_FOUND"
    rate(client, booking.id, 3)
    assert client.get(url, headers=headers(ANDREI)).json()["score"] == 3
    assert client.get(url, headers=headers(DARIA)).status_code == 403

    assert client.delete(url, headers=headers(DARIA)).status_code == 403
    assert client.delete(url, headers=headers(ANDREI)).status_code == 204
    assert client.get(url, headers=headers(ANDREI)).status_code == 404
    assert client.delete(url, headers=headers(ANDREI)).status_code == 404


# ---------- media facilității ----------


def test_the_facility_average_updates_with_each_rating(client, db):
    assert catalog_rating(client, TEREN) == {"average": None, "count": 0}
    first, second, third = (
        finished(db, user, day=day)
        for user, day in ((ANDREI, 2), (DARIA, 3), (ELENA, 4))
    )
    rate(client, first.id, 5)
    assert catalog_rating(client, TEREN) == {"average": 5.0, "count": 1}
    rate(client, second.id, 4, user=DARIA)
    rate(client, third.id, 4, user=ELENA)
    assert catalog_rating(client, TEREN) == {"average": 4.3, "count": 3}

    rate(client, first.id, 1)  # modificare
    assert catalog_rating(client, TEREN) == {"average": 3.0, "count": 3}
    client.delete(f"/v1/bookings/{first.id}/rating", headers=headers(ANDREI))
    assert catalog_rating(client, TEREN) == {"average": 4.0, "count": 2}
    assert catalog_rating(client, BAZIN) == {"average": None, "count": 0}


def test_facility_reviews_list_without_author_names(client, db):
    rate(client, finished(db, day=2).id, 3, "Apă cam rece.")
    rate(client, finished(db, DARIA, day=3).id, 5, "Excelent!", user=DARIA)
    rate(client, finished(db, facility=BAZIN).id, 1)  # altă facilitate

    response = client.get(f"/v1/facilities/{TEREN}/ratings", headers=headers(ELENA))
    assert response.status_code == 200
    data = response.json()
    assert data["summary"] == {"average": 4.0, "count": 2}
    assert data["totalItems"] == 2
    assert [item["score"] for item in data["items"]] == [5, 3]  # cele mai noi primele
    assert set(data["items"][0]) == {"score", "comment", "createdAt"}
    assert "Andrei" not in response.text and "Daria" not in response.text


def test_facility_reviews_paging_and_errors(client, db):
    for day, user in ((2, ANDREI), (3, DARIA), (4, ELENA)):
        rate(client, finished(db, user, day=day).id, 4, user=user)
    page = client.get(
        f"/v1/facilities/{TEREN}/ratings?page=2&pageSize=2", headers=headers(ANDREI)
    ).json()
    assert (page["totalItems"], page["totalPages"], len(page["items"])) == (3, 2, 1)
    missing = client.get("/v1/facilities/999/ratings", headers=headers(ANDREI))
    assert missing.status_code == 404
    assert client.get(f"/v1/facilities/{TEREN}/ratings").status_code == 401
