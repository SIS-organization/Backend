"""KAN-83: preferințele contului de administrator (`/admin/me/preferences`)."""

import pytest
from sqlalchemy import func, select, text

from app.models import (
    AdminPreferences,
    AuditEventType,
    AuditLogEntry,
    User,
    UserRole,
)
from app.services import audit_service
from tests.conftest import ADMIN, ANDREI, ELENA, VLAD, headers

URL = "/v1/admin/me/preferences"
DEFAULTS = {
    "emailIncidentsAndCancellations": True,
    "inAppNotifications": True,
    "dailyActivityReport": False,
}
CHANGED = {
    "emailIncidentsAndCancellations": False,
    "inAppNotifications": True,
    "dailyActivityReport": True,
}


def get(client, user=ADMIN):
    return client.get(URL, headers=headers(user))


def put(client, payload: dict, user=ADMIN):
    return client.put(URL, json=payload, headers=headers(user))


def saved_rows(db) -> int:
    return db.scalar(select(func.count()).select_from(AdminPreferences))


def logged(db) -> list[AuditLogEntry]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditLogEntry).where(
                AuditLogEntry.type == AuditEventType.PREFERENCES_UPDATED
            )
        )
    )


def test_defaults_before_saving(client, db):
    response = get(client)
    assert response.status_code == 200, response.text
    assert response.json() == DEFAULTS
    assert saved_rows(db) == 0  # citirea nu creează nimic


def test_save_and_reload(client, db):
    response = put(client, CHANGED)
    assert response.status_code == 200, response.text
    assert response.json() == CHANGED
    assert get(client).json() == CHANGED
    saved = db.get(AdminPreferences, ADMIN)
    assert saved.email_incidents_and_cancellations is False
    assert saved.daily_activity_report is True


def test_change_is_logged(client, db):
    put(client, CHANGED)
    [entry] = logged(db)
    assert entry.actor_user_id == ADMIN
    assert entry.target_user_id == ADMIN
    assert entry.reference == f"U-{ADMIN}"
    assert (entry.title, entry.result) == ("Preferințe actualizate", "Salvate")
    assert entry.description == (
        "E-mail pentru incidente și anulări: activ → oprit; "
        "Raport zilnic de activitate: oprit → activ"
    )


def test_same_values_are_not_logged(client, db):
    assert put(client, DEFAULTS).status_code == 200
    put(client, CHANGED)
    put(client, CHANGED)
    assert len(logged(db)) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"emailIncidentsAndCancellations": True, "inAppNotifications": True},
        {**DEFAULTS, "dailyActivityReport": "true"},
        {**DEFAULTS, "dailyActivityReport": 1},
        {**DEFAULTS, "dailyActivityReport": None},
        {**DEFAULTS, "userId": 3},
    ],
)
def test_invalid_body_is_400(client, db, payload):
    response = put(client, payload)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert saved_rows(db) == 0


def test_failure_rolls_back(client, db, monkeypatch):
    def failing(self, *args, **kwargs):
        raise RuntimeError("jurnal indisponibil")

    monkeypatch.setattr(audit_service.AuditService, "record", failing)
    # Eroarea neprevăzută devine 500 INTERNAL_ERROR (KAN-92).
    assert put(client, CHANGED).status_code == 500
    db.rollback()
    assert saved_rows(db) == 0


@pytest.fixture
def second_admin(db):
    """Un al doilea administrator (șters la final, cu preferințele lui)."""
    admin = User(
        email="admin2@usv.ro",
        first_name="Alt",
        last_name="Administrator",
        password_hash="!test",
        role=UserRole.ADMINISTRATOR,
    )
    db.add(admin)
    db.commit()
    yield admin.id
    db.rollback()
    db.execute(text("DELETE FROM users WHERE id = :id"), {"id": admin.id})
    db.commit()


def test_each_admin_has_own_preferences(client, db, second_admin):
    put(client, CHANGED)
    assert get(client, second_admin).json() == DEFAULTS
    assert db.get(AdminPreferences, second_admin) is None
    assert get(client).json() == CHANGED


# ---------- acces ----------


@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins(client, db, user):
    assert client.get(URL, headers=headers(user)).status_code == 403
    response = client.put(URL, json=CHANGED, headers=headers(user))
    assert response.status_code == 403
    assert saved_rows(db) == 0


def test_requires_authentication(client):
    assert client.get(URL).status_code == 401
    assert client.put(URL, json=CHANGED).status_code == 401
