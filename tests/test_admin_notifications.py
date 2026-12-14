"""Notificările din clopoțelul administratorilor (doar în aplicație).

O sesizare nouă și o alertă nelivrată ajung la administratorii activi care nu au
oprit „Notificări în platformă”; nimic nu pleacă pe e-mail, SMS sau push.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.core.config import get_settings
from app.models import (
    AccessStatus,
    Notification,
    NotificationCategory,
    NotificationDelivery,
    User,
    UserRole,
)
from app.services.admin_notifications import admin_recipients
from app.services.notification_delivery_service import NotificationDeliveryService
from tests.conftest import ADMIN, ANDREI, FAKE_NOW, TEREN, headers, make_booking

REPORTS = "/v1/facility-reports"
PREFERENCES = "/v1/admin/me/preferences"
TEXT = "Plasa de la poarta din stânga este ruptă de câteva zile."


def admin_notifications(db, user_id=ADMIN) -> list[Notification]:
    """Notificările administratorului, citite proaspăt, în ordinea creării."""
    db.expire_all()
    return list(
        db.scalars(
            select(Notification)
            .where(Notification.user_id == user_id)
            .order_by(Notification.id)
        )
    )


def send_report(client) -> dict:
    body = {"facilityId": TEREN, "description": TEXT}
    response = client.post(REPORTS, json=body, headers=headers(ANDREI))
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def second_admin(db):
    """Un al doilea administrator (șters la final, cu notificările lui)."""
    admin = User(
        email="admin2@usv.ro",
        first_name="Alt",
        last_name="Administrator",
        password_hash="!test",
        role=UserRole.ADMINISTRATOR,
    )
    db.add(admin)
    db.commit()
    yield admin
    db.rollback()
    db.execute(text("DELETE FROM notifications WHERE user_id = :id"), {"id": admin.id})
    db.execute(text("DELETE FROM users WHERE id = :id"), {"id": admin.id})
    db.commit()


# ---------- sesizare nouă ----------


def test_new_report_notifies_the_administrator_in_app(client, db):
    report = send_report(client)
    [notification] = admin_notifications(db)
    assert notification.category == NotificationCategory.FACILITY_REPORT_NEW
    assert notification.title.startswith("Sesizare nouă: ")
    assert report["code"] in notification.body
    assert "Andrei Munteanu" in notification.body
    # Doar în aplicație: nicio livrare pe e-mail, SMS sau push.
    assert db.scalars(select(NotificationDelivery)).all() == []


def test_notification_appears_in_the_bell_with_a_link(client, db):
    send_report(client)
    response = client.get("/v1/notifications", headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["unreadCount"] == 1
    [item] = body["items"]
    assert item["category"] == "facility_report_new"
    assert item["deliveredVia"] == ["in_app"]
    assert item["action"] == {
        "type": "open_admin_page",
        "label": "Vezi sesizările",
        "href": "/admin/sesizari?stare=noi",
    }


def test_only_admins_who_keep_in_app_notifications(client, db, second_admin):
    assert (
        client.put(
            PREFERENCES, json={"inAppNotifications": False}, headers=headers(ADMIN)
        ).status_code
        == 200
    )
    send_report(client)
    assert admin_notifications(db) == []
    [notification] = admin_notifications(db, second_admin.id)
    assert notification.category == NotificationCategory.FACILITY_REPORT_NEW


def test_inactive_admins_are_skipped(db, second_admin):
    second_admin.access_status = AccessStatus.SUSPENDED
    db.commit()
    assert admin_recipients(db) == [ADMIN]


def test_the_reporter_gets_nothing(client, db):
    send_report(client)
    assert admin_notifications(db, ANDREI) == []


# ---------- alertă nelivrată ----------


def test_failed_delivery_notifies_the_administrator_once(client, db, monkeypatch):
    monkeypatch.setattr(get_settings(), "notification_simulated_failures", ["sms"])
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    response = client.post(
        "/v1/admin/incidents",
        json={
            "facilityId": TEREN,
            "type": "repair",
            "startTime": "2030-01-08T08:00:00+02:00",
            "endTime": "2030-01-08T14:00:00+02:00",
            "publicReason": "Reparație la gazon",
            "notifyChannels": ["sms"],
            "confirmed": True,
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 201, response.text
    service = NotificationDeliveryService(db)
    limit = get_settings().notification_max_attempts
    for attempt in range(limit):
        monkeypatch.setattr(
            "app.services.notification_delivery_service.now_local",
            lambda attempt=attempt: FAKE_NOW + timedelta(days=attempt + 1),
        )
        assert service.process_due() == 1
    db.commit()

    [notification] = admin_notifications(db)
    assert notification.category == NotificationCategory.DELIVERY_FAILED
    assert notification.title.startswith("Notificare nelivrată: ")
    assert "Andrei Munteanu" in notification.body
    assert f"{limit} încercări" in notification.body

    # O reîncercare manuală eșuată nu mai adaugă altă notificare.
    [delivery] = db.scalars(select(NotificationDelivery)).all()
    retried = client.post(
        f"/v1/admin/notification-deliveries/{delivery.id}/retry", headers=headers(ADMIN)
    )
    assert retried.status_code == 202, retried.text
    assert len(admin_notifications(db)) == 1
