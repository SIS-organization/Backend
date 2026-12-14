"""KAN-109: sesizările utilizatorilor (`/facility-reports`) și gestionarea lor
de către administratori (`/admin/facility-reports`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.models import (
    AuditEventType,
    AuditLogEntry,
    FacilityReport,
    Notification,
    NotificationCategory,
    NotificationDelivery,
)
from app.models.enums import ADMIN_ONLY_CATEGORIES
from tests.conftest import (
    ADMIN,
    ANDREI,
    BAZIN,
    DARIA,
    FAKE_NOW,
    TEREN,
    headers,
    make_booking,
)

URL = "/v1/facility-reports"
ADMIN_URL = "/v1/admin/facility-reports"
TEXT = "Plasa porții din stânga este ruptă."
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32


def send(client, user=ANDREI, **body):
    payload = {"facilityId": TEREN, "description": TEXT, **body}
    return client.post(URL, json=payload, headers=headers(user))


def created(client, user=ANDREI, **body) -> dict:
    response = send(client, user, **body)
    assert response.status_code == 201, response.text
    return response.json()


def upload(client, report_id, data=PNG, content_type="image/png", user=ANDREI):
    return client.put(
        f"{URL}/{report_id}/photo",
        content=data,
        headers={**headers(user), "Content-Type": content_type},
    )


def update(client, report_id, user=ADMIN, **body):
    return client.patch(f"{ADMIN_URL}/{report_id}", json=body, headers=headers(user))


def notifications(db) -> list[Notification]:
    """Notificările autorilor (fără cele din clopoțelul administratorilor,
    verificate în test_admin_notifications.py)."""
    return db.scalars(
        select(Notification)
        .where(Notification.category.not_in(ADMIN_ONLY_CATEGORIES))
        .order_by(Notification.id)
    ).all()


# ---------- trimiterea ----------


def test_a_report_is_sent_and_appears_for_the_administrator(client):
    report = created(client, description="  " + TEXT + "  ")
    assert report["code"] == f"SES-{report['id']}"
    assert (report["status"], report["facilityName"]) == ("new", "Teren")
    assert report["description"] == TEXT
    assert report["hasPhoto"] is False and report["resolvedAt"] is None
    assert report["createdAt"] == "2030-01-07T09:00:00+02:00"

    page = client.get(ADMIN_URL, headers=headers(ADMIN)).json()
    assert [r["id"] for r in page["items"]] == [report["id"]]
    assert page["items"][0]["reporter"]["name"] == "Andrei Munteanu"
    assert page["totals"] == {"new": 1, "inProgress": 0, "resolved": 0}


@pytest.mark.parametrize(
    "body",
    [
        {"description": "Rupt."},  # sub 10 caractere
        {"description": "          scurt     "},
        {"description": "x" * 1001},
        {"facilityId": 0},
        {"bookingId": "nu"},
    ],
)
def test_invalid_reports(client, body):
    response = send(client, **body)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_unknown_facility(client):
    assert send(client, facilityId=999).status_code == 404


def test_the_booking_must_be_mine_and_at_the_same_facility(client, db):
    mine = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 3, 10))
    hers = make_booking(db, DARIA, TEREN, datetime(2030, 1, 4, 10))
    pool = make_booking(db, ANDREI, BAZIN, datetime(2030, 1, 3, 10))
    assert created(client, bookingId=mine.id)["bookingId"] == mine.id
    for booking_id in (hers.id, pool.id, 999_999):
        response = send(client, bookingId=booking_id)
        assert response.status_code == 422
        assert response.json()["code"] == "INVALID_BOOKING"


def test_at_most_10_reports_in_24_hours(client, db):
    db.add(
        FacilityReport(
            user_id=ANDREI,
            facility_id=TEREN,
            description=TEXT,
            created_at=FAKE_NOW - timedelta(hours=25),  # nu se mai numără
        )
    )
    db.commit()
    for _ in range(10):
        created(client)
    response = send(client)
    assert response.status_code == 429
    assert response.json()["code"] == "REPORT_LIMIT_REACHED"
    assert send(client, user=DARIA).status_code == 201  # limita e per utilizator


def test_unauthenticated(client):
    assert (
        client.post(URL, json={"facilityId": TEREN, "description": TEXT}).status_code
        == 401
    )
    assert client.get(ADMIN_URL).status_code == 401


# ---------- sesizările mele ----------


def test_each_user_sees_only_own_reports(client):
    mine = created(client)
    created(client, user=DARIA)
    page = client.get(URL, headers=headers(ANDREI)).json()
    assert [r["id"] for r in page["items"]] == [mine["id"]]
    assert client.get(f"{URL}/{mine['id']}", headers=headers(ANDREI)).status_code == 200
    other = client.get(f"{URL}/{mine['id']}", headers=headers(DARIA))
    assert other.status_code == 404  # nu află că sesizarea există


def test_my_reports_filter_by_status(client):
    first = created(client)
    created(client)
    update(client, first["id"], status="resolved")
    page = client.get(f"{URL}?status=resolved", headers=headers(ANDREI)).json()
    assert [r["id"] for r in page["items"]] == [first["id"]]


# ---------- fotografia ----------


@pytest.mark.parametrize(
    ("data", "content_type"),
    [(PNG, "image/png"), (JPEG, "image/jpeg"), (WEBP, "image/webp")],
)
def test_photo_upload_and_download(client, data, content_type):
    report = created(client)
    response = upload(client, report["id"], data, content_type)
    assert response.status_code == 200, response.text
    assert response.json()["hasPhoto"] is True

    photo = client.get(f"{URL}/{report['id']}/photo", headers=headers(ANDREI))
    assert photo.status_code == 200
    assert photo.content == data
    assert photo.headers["content-type"] == content_type
    assert photo.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in photo.headers["content-security-policy"]
    admin = client.get(f"{URL}/{report['id']}/photo", headers=headers(ADMIN))
    assert admin.status_code == 200
    other = client.get(f"{URL}/{report['id']}/photo", headers=headers(DARIA))
    assert other.status_code == 404


@pytest.mark.parametrize(
    ("data", "content_type"),
    [
        (b"<svg onload=alert(1)>", "image/svg+xml"),
        (b"GIF89a....", "image/gif"),
        (PNG, "image/jpeg"),  # conținutul nu este imaginea declarată
        (b"<html>nu e imagine</html>", "image/png"),
        (b"", "image/png"),
    ],
)
def test_only_real_jpeg_png_or_webp_photos(client, data, content_type):
    report = created(client)
    response = upload(client, report["id"], data, content_type)
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_PHOTO"


def test_photos_over_2_mb_are_refused(client):
    report = created(client)
    response = upload(client, report["id"], PNG + b"\x00" * (2 * 1024 * 1024))
    assert response.status_code == 413
    assert response.json()["code"] == "PHOTO_TOO_LARGE"


def test_only_the_author_adds_a_photo_and_only_while_new(client):
    report = created(client)
    assert upload(client, report["id"], user=DARIA).status_code == 404
    update(client, report["id"], status="in_progress")
    response = upload(client, report["id"])
    assert response.status_code == 409
    assert response.json()["code"] == "REPORT_NOT_EDITABLE"


def test_no_photo(client):
    report = created(client)
    response = client.get(f"{URL}/{report['id']}/photo", headers=headers(ANDREI))
    assert response.status_code == 404
    assert response.json()["code"] == "PHOTO_NOT_FOUND"


# ---------- administratorul ----------


def test_resolving_notifies_the_author_in_app_and_by_email(client, db):
    report = created(client)
    response = update(
        client, report["id"], status="resolved", adminNote="Plasa a fost înlocuită."
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "resolved"
    assert data["resolvedAt"] == "2030-01-07T09:00:00+02:00"
    assert data["resolvedBy"] == ADMIN
    assert data["adminNote"] == "Plasa a fost înlocuită."

    [notification] = notifications(db)
    assert notification.user_id == ANDREI
    assert notification.category == NotificationCategory.REPORT_UPDATE
    assert notification.title == f"Sesizarea {data['code']} a fost rezolvată"
    assert "Plasa a fost înlocuită." in notification.body
    [delivery] = db.scalars(select(NotificationDelivery)).all()
    assert delivery.channel == "email" and delivery.reference == data["code"]

    mine = client.get(f"{URL}/{report['id']}", headers=headers(ANDREI)).json()
    assert (
        mine["status"] == "resolved" and mine["adminNote"] == "Plasa a fost înlocuită."
    )


def test_status_flow_with_notifications_and_audit(client, db):
    report = created(client)
    assert update(client, report["id"], status="in_progress").status_code == 200
    assert update(client, report["id"], status="resolved").status_code == 200
    reopened = update(client, report["id"], status="in_progress").json()
    assert reopened["resolvedAt"] is None and reopened["resolvedBy"] is None

    titles = [n.title for n in notifications(db)]
    assert titles == [
        f"Sesizarea {report['code']} este în lucru",
        f"Sesizarea {report['code']} a fost rezolvată",
        f"Sesizarea {report['code']} a fost redeschisă",
    ]
    entries = db.scalars(select(AuditLogEntry).order_by(AuditLogEntry.id)).all()
    assert [e.type for e in entries] == [AuditEventType.REPORT_STATUS_CHANGED] * 3
    assert [e.result for e in entries] == [
        "Nouă → În lucru",
        "În lucru → Rezolvată",
        "Rezolvată → În lucru",
    ]
    assert entries[0].actor_user_id == ADMIN and entries[0].reference == report["code"]


@pytest.mark.parametrize(
    ("start", "target", "code"),
    [
        ("in_progress", "new", "INVALID_STATUS_TRANSITION"),
        ("resolved", "new", "INVALID_STATUS_TRANSITION"),
        ("in_progress", "in_progress", "REPORT_STATUS_UNCHANGED"),
    ],
)
def test_invalid_status_changes(client, db, start, target, code):
    report = created(client)
    update(client, report["id"], status=start)
    response = update(client, report["id"], status=target)
    assert response.status_code == 409
    assert response.json()["code"] == code


def test_a_note_alone_is_saved_without_notification(client, db):
    report = created(client)
    response = update(client, report["id"], adminNote="  Verificăm mâine.  ")
    assert response.json()["adminNote"] == "Verificăm mâine."
    assert response.json()["status"] == "new"
    assert notifications(db) == []
    cleared = update(client, report["id"], adminNote="")
    assert cleared.json()["adminNote"] is None


def test_an_empty_update_is_refused(client):
    report = created(client)
    response = update(client, report["id"])
    assert response.status_code == 400


def test_admin_list_filters_and_totals(client):
    first = created(client)
    created(client, user=DARIA, facilityId=BAZIN)
    update(client, first["id"], status="in_progress")
    page = client.get(f"{ADMIN_URL}?status=new", headers=headers(ADMIN)).json()
    assert [r["facilityName"] for r in page["items"]] == ["Bazin"]
    assert page["totals"] == {"new": 1, "inProgress": 1, "resolved": 0}
    pool = client.get(f"{ADMIN_URL}?facilityId={BAZIN}", headers=headers(ADMIN)).json()
    assert pool["totals"] == {"new": 1, "inProgress": 0, "resolved": 0}
    detail = client.get(f"{ADMIN_URL}/{first['id']}", headers=headers(ADMIN)).json()
    assert detail["reporter"]["email"].endswith("usv.ro")


def test_only_administrators_manage_reports(client):
    report = created(client)
    assert client.get(ADMIN_URL, headers=headers(ANDREI)).status_code == 403
    assert (
        update(client, report["id"], user=ANDREI, status="resolved").status_code == 403
    )
    assert update(client, 999_999, status="resolved").status_code == 404


def test_the_photo_is_not_in_the_lists(client, db):
    report = created(client)
    upload(client, report["id"])
    page = client.get(ADMIN_URL, headers=headers(ADMIN))
    assert page.json()["items"][0]["hasPhoto"] is True
    assert "photo" not in page.json()["items"][0]
