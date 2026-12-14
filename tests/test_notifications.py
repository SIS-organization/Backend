"""KAN-50: centrul de notificări al utilizatorului.

GET /notifications (taburi, filtre, paginare, unreadCount), GET /unread-count,
POST /read-all, GET și PATCH /notifications/{id}.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
Notificările sunt inserate direct în DB, cu `created_at` explicit, ca ordinea
să fie sigură.
"""

from datetime import datetime, timedelta

import pytest

from app.models import (
    BookingStatus,
    DeliveryStatus,
    Notification,
    NotificationCategory,
    NotificationDelivery,
    WaitlistEntry,
    WaitlistStatus,
)
from tests.conftest import (
    ANDREI,
    DARIA,
    FAKE_NOW,
    TEREN,
    headers,
    make_booking,
    slot,
)

URL = "/v1/notifications"
C = NotificationCategory


def note(
    db,
    category=C.BOOKING_CONFIRMATION,
    user_id=ANDREI,
    minutes_ago=0,
    read=False,
    title="Titlu",
    **links,
) -> Notification:
    """O notificare creată acum `minutes_ago` minute (față de FAKE_NOW)."""
    created = FAKE_NOW - timedelta(minutes=minutes_ago)
    notification = Notification(
        user_id=user_id,
        category=category,
        title=title,
        body="Text",
        created_at=created,
        read_at=created if read else None,
        **links,
    )
    db.add(notification)
    db.commit()
    return notification


def get(client, path="", user=ANDREI, **params):
    return client.get(URL + path, params=params, headers=headers(user))


def unread(client, user=ANDREI) -> int:
    response = get(client, "/unread-count", user)
    assert response.status_code == 200
    return response.json()["unreadCount"]


# ---------- lista ----------


def test_empty_list(client):
    response = get(client)
    assert response.status_code == 200
    assert response.json() == {
        "page": 1,
        "pageSize": 20,
        "totalItems": 0,
        "totalPages": 0,
        "unreadCount": 0,
        "items": [],
    }


def test_list_shows_only_my_notifications_newest_first(client, db):
    older = note(db, minutes_ago=60, title="Mai veche")
    newer = note(db, minutes_ago=5, title="Mai nouă", read=True)
    note(db, user_id=DARIA, title="A Dariei")

    body = get(client).json()
    assert [n["id"] for n in body["items"]] == [newer.id, older.id]
    assert body["totalItems"] == 2
    assert body["unreadCount"] == 1


def test_notification_fields(client, db):
    booking = make_booking(db)
    n = note(db, booking_id=booking.id, title="Rezervarea este confirmată")

    [item] = get(client).json()["items"]
    assert item == {
        "id": n.id,
        "category": "booking_confirmation",
        "priority": "normal",
        "title": "Rezervarea este confirmată",
        "body": "Text",
        "read": False,
        "readAt": None,
        "createdAt": "2030-01-07T09:00:00+02:00",
        "deliveredVia": ["in_app"],
        "related": {
            "bookingId": booking.id,
            "facilityId": TEREN,
            "waitlistEntryId": None,
            "incidentId": None,
        },
        "action": {
            "type": "open_booking",
            "label": "Vezi rezervarea",
            "href": f"/bookings/{booking.id}",
        },
        "offer": None,
    }


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, ["confirmare", "oferta", "incident", "mentenanta", "plata"]),
        ({"tab": "unread"}, ["confirmare", "incident", "plata"]),
        ({"tab": "bookings"}, ["confirmare", "plata"]),
        ({"tab": "waitlist"}, ["oferta"]),
        ({"tab": "campus_incidents"}, ["incident", "mentenanta"]),
        ({"read": "true"}, ["oferta", "mentenanta"]),
        ({"read": "false"}, ["confirmare", "incident", "plata"]),
        ({"category": "maintenance"}, ["mentenanta"]),
        ({"tab": "campus_incidents", "read": "false"}, ["incident"]),
        ({"tab": "bookings", "category": "payment_receipt"}, ["plata"]),
        # combinații imposibile: listă goală, nu eroare
        ({"tab": "bookings", "category": "maintenance"}, []),
        ({"tab": "unread", "read": "true"}, []),
    ],
)
def test_tabs_and_filters(client, db, params, expected):
    note(db, C.BOOKING_CONFIRMATION, minutes_ago=1, title="confirmare")
    note(db, C.WAITLIST_OFFER, minutes_ago=2, title="oferta", read=True)
    note(db, C.INCIDENT_URGENT, minutes_ago=3, title="incident")
    note(db, C.MAINTENANCE, minutes_ago=4, title="mentenanta", read=True)
    note(db, C.PAYMENT_RECEIPT, minutes_ago=5, title="plata")

    body = get(client, **params).json()
    assert [n["title"] for n in body["items"]] == expected
    assert body["totalItems"] == len(expected)
    assert body["unreadCount"] == 3  # mereu totalul, indiferent de filtre


def test_pagination(client, db):
    for i in range(25):
        note(db, minutes_ago=i, title=f"N{i}")

    body = get(client, page=3, pageSize=10).json()
    assert [n["title"] for n in body["items"]] == [f"N{i}" for i in range(20, 25)]
    assert (body["page"], body["pageSize"], body["totalItems"], body["totalPages"]) == (
        3,
        10,
        25,
        3,
    )


@pytest.mark.parametrize(
    "params",
    [
        {"tab": "altceva"},
        {"category": "necunoscuta"},
        {"page": 0},
        {"pageSize": 101},
        {"read": "poate"},
    ],
)
def test_invalid_filters(client, params):
    assert get(client, **params).status_code == 400


def test_requires_authentication(client):
    assert client.get(URL).status_code == 401
    assert client.get(URL + "/unread-count").status_code == 401
    assert client.post(URL + "/read-all").status_code == 401
    assert client.patch(URL + "/1", json={"read": True}).status_code == 401


# ---------- prezentarea ----------


def test_delivered_via_lists_only_successful_external_channels(client, db):
    n = note(db, C.MAINTENANCE)
    for channel, status in [
        ("email", DeliveryStatus.SENT),
        ("sms", DeliveryStatus.FAILED),
        ("push", DeliveryStatus.RETRYING),
    ]:
        db.add(
            NotificationDelivery(notification_id=n.id, channel=channel, status=status)
        )
    db.commit()

    [item] = get(client).json()["items"]
    assert item["deliveredVia"] == ["in_app", "email"]


def test_urgent_incident_has_urgent_priority(client, db):
    note(db, C.INCIDENT_URGENT)
    assert get(client).json()["items"][0]["priority"] == "urgent"


@pytest.mark.parametrize(
    ("start", "status"),
    [
        (datetime(2030, 1, 7, 7), BookingStatus.CONFIRMED),  # s-a încheiat
        (datetime(2030, 1, 8, 10), BookingStatus.CANCELLED),
    ],
)
def test_no_action_for_finished_or_cancelled_bookings(client, db, start, status):
    booking = make_booking(db, start=start, status=status)
    note(db, booking_id=booking.id)
    [item] = get(client).json()["items"]
    assert item["action"] is None
    assert item["related"]["bookingId"] == booking.id


def waitlist_offer(db, *, replace=True, expires_in=15, status=WaitlistStatus.OFFERED):
    """Oferta pentru 10:00 din lista de așteptare (mutare de la 15:00 cu `replace`)."""
    current = make_booking(db, start=datetime(2030, 1, 8, 15)) if replace else None
    entry = WaitlistEntry(
        user_id=ANDREI,
        facility_id=TEREN,
        start_time=datetime(2030, 1, 8, 10),
        end_time=datetime(2030, 1, 8, 11),
        status=status,
        replace_booking_id=current.id if current else None,
        offered_at=FAKE_NOW,
        offer_expires_at=FAKE_NOW + timedelta(minutes=expires_in),
    )
    db.add(entry)
    db.commit()
    note(
        db,
        C.WAITLIST_OFFER,
        booking_id=current.id if current else None,
        waitlist_entry_id=entry.id,
    )
    return entry, current


def test_open_waitlist_offer_for_a_move(client, db):
    entry, current = waitlist_offer(db)
    [item] = get(client).json()["items"]
    assert item["action"] == {
        "type": "accept_waitlist_offer",
        "label": "Solicită mutarea la 10:00",
        "href": f"/waitlist/{entry.id}/accept",
    }
    assert item["offer"] == {
        "current": {
            "startTime": "2030-01-08T15:00:00+02:00",
            "endTime": "2030-01-08T16:00:00+02:00",
        },
        "alternative": {
            "startTime": "2030-01-08T10:00:00+02:00",
            "endTime": "2030-01-08T11:00:00+02:00",
        },
        "replacesNotAdds": True,
        "offerExpiresAt": "2030-01-07T09:15:00+02:00",
    }
    assert item["related"]["waitlistEntryId"] == entry.id
    assert item["related"]["facilityId"] == TEREN


def test_open_waitlist_offer_for_a_new_booking(client, db):
    waitlist_offer(db, replace=False)
    [item] = get(client).json()["items"]
    assert item["action"]["label"] == "Rezervă intervalul de la 10:00"
    assert item["offer"]["current"] is None
    assert item["offer"]["replacesNotAdds"] is False


@pytest.mark.parametrize(
    "kwargs",
    [{"expires_in": -1}, {"status": WaitlistStatus.FULFILLED}],
)
def test_closed_waitlist_offer_has_no_action(client, db, kwargs):
    waitlist_offer(db, **kwargs)
    [item] = get(client).json()["items"]
    assert item["action"] is None
    assert item["offer"] is None


# ---------- o notificare ----------


def test_get_one(client, db):
    n = note(db, title="Una")
    response = get(client, f"/{n.id}")
    assert response.status_code == 200
    assert response.json()["title"] == "Una"
    assert response.json()["read"] is False  # citirea detaliilor nu o marchează


@pytest.mark.parametrize("path", ["/999", "/OTHER"])
def test_get_someone_elses_or_missing_is_404(client, db, path):
    other = note(db, user_id=DARIA)
    response = get(client, path.replace("OTHER", str(other.id)))
    assert response.status_code == 404
    assert response.json()["code"] == "NOTIFICATION_NOT_FOUND"


@pytest.mark.parametrize("path", ["/0", "/2147483648", "/abc"])
def test_invalid_id_is_400(client, path):
    assert get(client, path).status_code == 400


# ---------- marcarea ca citite ----------


def patch(client, notification_id, body, user=ANDREI):
    return client.patch(f"{URL}/{notification_id}", json=body, headers=headers(user))


def test_mark_read_and_unread(client, db):
    n = note(db)
    note(db, minutes_ago=1)
    assert unread(client) == 2

    response = patch(client, n.id, {"read": True})
    assert response.status_code == 200
    assert response.json()["read"] is True
    assert response.json()["readAt"] == "2030-01-07T09:00:00+02:00"
    assert unread(client) == 1

    response = patch(client, n.id, {"read": False})
    assert response.json()["read"] is False
    assert response.json()["readAt"] is None
    assert unread(client) == 2


def test_mark_read_twice_keeps_the_first_read_time(client, db, monkeypatch):
    n = note(db)
    patch(client, n.id, {"read": True})
    monkeypatch.setattr(
        "app.services.notification_service.now_local",
        lambda: FAKE_NOW + timedelta(hours=1),
    )
    response = patch(client, n.id, {"read": True})
    assert response.json()["readAt"] == "2030-01-07T09:00:00+02:00"


def test_cannot_mark_someone_elses(client, db):
    other = note(db, user_id=DARIA)
    response = patch(client, other.id, {"read": True})
    assert response.status_code == 404
    db.expire_all()
    assert db.get(Notification, other.id).read_at is None


@pytest.mark.parametrize(
    "body", [{}, {"read": "da"}, {"read": True, "userId": DARIA}, {"read": None}]
)
def test_invalid_patch_body(client, db, body):
    n = note(db)
    assert patch(client, n.id, body).status_code == 400


def test_read_all(client, db):
    for i in range(3):
        note(db, minutes_ago=i)
    note(db, minutes_ago=10, read=True)
    other = note(db, user_id=DARIA)

    response = client.post(URL + "/read-all", headers=headers(ANDREI))
    assert response.status_code == 204
    assert response.content == b""
    assert unread(client) == 0
    assert unread(client, DARIA) == 1  # ale altora rămân neatinse
    db.expire_all()
    assert db.get(Notification, other.id).read_at is None
    # a doua oară: nimic de marcat, tot 204
    assert client.post(URL + "/read-all", headers=headers(ANDREI)).status_code == 204


# ---------- contorul se actualizează (criteriul din Jira) ----------


def test_counter_follows_the_users_actions(client, db):
    assert unread(client) == 0

    created = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, **slot(8, 10)},
        headers=headers(ANDREI),
    )
    assert created.status_code == 201
    assert unread(client) == 1  # confirmarea rezervării (KAN-49)

    client.post(f"/v1/bookings/{created.json()['id']}/cancel", headers=headers(ANDREI))
    assert unread(client) == 2  # anunțul anulării

    [cancellation, confirmation] = get(client).json()["items"]
    assert cancellation["category"] == "cancellation"
    patch(client, confirmation["id"], {"read": True})
    assert unread(client) == 1

    client.post(URL + "/read-all", headers=headers(ANDREI))
    assert unread(client) == 0
