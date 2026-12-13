"""KAN-52: preferințele de notificare (`/users/me/notification-preferences`).

Utilizatorul poate opri e-mailul (general sau pe categorii), dar urgențele nu
dispar: incidentele urgente rămân pe e-mail, iar notificările în aplicație nu
pot fi oprite. Testele verifică și efectul asupra cozii de livrări: un e-mail
oprit nu mai intră în coadă.
"""

import pytest
from sqlalchemy import select

from app.models import (
    Notification,
    NotificationCategory,
    NotificationDelivery,
    NotificationPreferences,
)
from app.models.enums import ADMIN_ONLY_CATEGORIES
from app.services.notification_delivery_service import NotificationDeliveryService
from tests.conftest import ANDREI, DARIA, TEREN, headers, slot

URL = "/v1/users/me/notification-preferences"
C = NotificationCategory
# Categoriile din matricea utilizatorului (fără cele doar pentru administratori).
USER_CATEGORIES = [c for c in C if c not in ADMIN_ONLY_CATEGORIES]


def get(client, user=ANDREI):
    response = client.get(URL, headers=headers(user))
    assert response.status_code == 200, response.text
    return response.json()


def put(client, body, user=ANDREI):
    return client.put(URL, json=body, headers=headers(user))


def channels_of(prefs, category: str) -> list[str]:
    [row] = [r for r in prefs["categories"] if r["category"] == category]
    return row["channels"]


def enqueue(db, category, user_id=ANDREI) -> list[str]:
    """Pune în coadă o notificare cu e-mail și întoarce canalele livrărilor."""
    notification = Notification(
        user_id=user_id, category=category, title="Test", body="Test"
    )
    db.add(notification)
    created = NotificationDeliveryService(db).enqueue(
        notification, ["email", "in_app"], "REF"
    )
    db.commit()
    return [d.channel for d in created]


# ---------- citire ----------


def test_defaults_without_saved_preferences(client):
    prefs = get(client)
    assert prefs["channels"] == {
        "push": {"enabled": False, "deviceActive": False},
        "email": {"enabled": True, "address": "andrei.munteanu@student.usv.ro"},
        "sms": {"enabled": False, "numberMasked": None, "urgentOnly": True},
    }
    assert [r["category"] for r in prefs["categories"]] == [
        c.value for c in USER_CATEGORIES
    ]
    assert all(r["channels"] == ["in_app", "email"] for r in prefs["categories"])


def test_requires_authentication(client):
    assert client.get(URL).status_code == 401
    assert client.put(URL, json={}).status_code == 401


# ---------- salvare ----------


def test_turn_email_off_globally(client, db):
    response = put(client, {"channels": {"email": {"enabled": False}}})
    assert response.status_code == 200
    assert response.json()["channels"]["email"]["enabled"] is False
    assert get(client)["channels"]["email"]["enabled"] is False
    # Matricea pe categorii rămâne cum era (comutatorul general e separat).
    assert channels_of(get(client), "reminder") == ["in_app", "email"]


def test_turn_email_off_for_some_categories(client, db):
    response = put(
        client,
        {
            "categories": [
                {"category": "reminder", "channels": ["in_app"]},
                {"category": "maintenance", "channels": ["in_app"]},
            ]
        },
    )
    assert response.status_code == 200
    prefs = response.json()
    assert channels_of(prefs, "reminder") == ["in_app"]
    assert channels_of(prefs, "maintenance") == ["in_app"]
    assert channels_of(prefs, "cancellation") == ["in_app", "email"]
    row = db.get(NotificationPreferences, ANDREI)
    assert row.email_muted_categories == ["reminder", "maintenance"]


def test_categories_not_sent_stay_unchanged(client):
    put(client, {"categories": [{"category": "reminder", "channels": ["in_app"]}]})
    put(client, {"categories": [{"category": "maintenance", "channels": ["in_app"]}]})
    prefs = get(client)
    assert channels_of(prefs, "reminder") == ["in_app"]
    assert channels_of(prefs, "maintenance") == ["in_app"]


def test_turn_email_back_on_for_a_category(client):
    put(client, {"categories": [{"category": "reminder", "channels": ["in_app"]}]})
    put(
        client,
        {"categories": [{"category": "reminder", "channels": ["in_app", "email"]}]},
    )
    assert channels_of(get(client), "reminder") == ["in_app", "email"]


def test_preferences_are_per_user(client):
    put(client, {"channels": {"email": {"enabled": False}}}, user=ANDREI)
    assert get(client, DARIA)["channels"]["email"]["enabled"] is True


def test_empty_body_changes_nothing(client):
    response = put(client, {})
    assert response.status_code == 200
    assert response.json() == get(client)


# ---------- urgențele nu dispar ----------


def test_urgent_incidents_cannot_lose_email(client):
    response = put(
        client,
        {"categories": [{"category": "incident_urgent", "channels": ["in_app"]}]},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "URGENT_CHANNEL_REQUIRED"
    assert channels_of(get(client), "incident_urgent") == ["in_app", "email"]


def test_urgent_stays_on_email_even_with_email_off(client, db):
    put(client, {"channels": {"email": {"enabled": False}}})
    assert channels_of(get(client), "incident_urgent") == ["in_app", "email"]
    assert enqueue(db, C.INCIDENT_URGENT) == ["email"]


def test_in_app_cannot_be_turned_off(client):
    response = put(
        client, {"categories": [{"category": "reminder", "channels": ["email"]}]}
    )
    assert response.status_code == 422
    assert response.json()["code"] == "IN_APP_REQUIRED"


# ---------- canale indisponibile și cereri greșite ----------


@pytest.mark.parametrize("channel", ["push", "sms"])
def test_push_and_sms_cannot_be_enabled(client, channel):
    response = put(client, {"channels": {channel: {"enabled": True}}})
    assert response.status_code == 422
    assert response.json()["code"] == "CHANNEL_UNAVAILABLE"
    assert response.json()["extensions"] == {"channel": channel}


@pytest.mark.parametrize("channel", ["push", "sms"])
def test_push_and_sms_cannot_be_added_to_a_category(client, channel):
    response = put(
        client,
        {"categories": [{"category": "reminder", "channels": ["in_app", channel]}]},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "CHANNEL_UNAVAILABLE"


def test_turning_push_off_is_accepted(client):
    response = put(client, {"channels": {"push": {"enabled": False}}})
    assert response.status_code == 200


def test_duplicate_category(client):
    response = put(
        client,
        {
            "categories": [
                {"category": "reminder", "channels": ["in_app"]},
                {"category": "reminder", "channels": ["in_app", "email"]},
            ]
        },
    )
    assert response.status_code == 422
    assert response.json()["code"] == "DUPLICATE_CATEGORY"


@pytest.mark.parametrize(
    "body",
    [
        {"channels": {"email": {"enabled": "da"}}},
        {"channels": {"fax": {"enabled": True}}},
        {"categories": [{"category": "necunoscuta", "channels": ["in_app"]}]},
        {"categories": [{"category": "reminder", "channels": ["porumbel"]}]},
        {"categories": [{"category": "reminder"}]},
        {"userId": DARIA},
    ],
)
def test_invalid_bodies(client, body):
    assert put(client, body).status_code == 400


def test_a_rejected_request_saves_nothing(client, db):
    response = put(
        client,
        {
            "channels": {"email": {"enabled": False}},
            "categories": [{"category": "incident_urgent", "channels": ["in_app"]}],
        },
    )
    assert response.status_code == 422
    assert get(client)["channels"]["email"]["enabled"] is True
    assert db.get(NotificationPreferences, ANDREI) is None


# ---------- efectul asupra livrărilor ----------


def test_default_sends_email(db):
    assert enqueue(db, C.REMINDER) == ["email"]


def test_email_off_globally_skips_email(client, db):
    put(client, {"channels": {"email": {"enabled": False}}})
    assert enqueue(db, C.REMINDER) == []
    assert enqueue(db, C.CANCELLATION) == []


def test_email_off_for_a_category_skips_only_that_category(client, db):
    put(client, {"categories": [{"category": "reminder", "channels": ["in_app"]}]})
    assert enqueue(db, C.REMINDER) == []
    assert enqueue(db, C.CANCELLATION) == ["email"]
    assert enqueue(db, C.REMINDER, user_id=DARIA) == ["email"]


def test_booking_confirmation_respects_preferences(client, db):
    """Fluxul real: confirmarea rezervării (KAN-49) ține cont de preferințe, dar
    notificarea în aplicație apare oricum."""
    put(
        client,
        {"categories": [{"category": "booking_confirmation", "channels": ["in_app"]}]},
    )
    created = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, **slot(8, 10)},
        headers=headers(ANDREI),
    )
    assert created.status_code == 201
    db.expire_all()
    assert len(db.scalars(select(Notification)).all()) == 1
    assert db.scalars(select(NotificationDelivery)).all() == []
