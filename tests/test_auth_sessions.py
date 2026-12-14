"""Sesiunile de autentificare: `POST /auth/refresh` și `POST /auth/logout`.

Token-ul de reînnoire este opac, se păstrează doar ca amprentă și se rotește la
fiecare reînnoire; refolosirea unui token rotit încheie sesiunea. După deconectare
nici token-ul de reînnoire, nici cel de acces nu mai sunt acceptate.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.security import create_access_token, decode_access_token
from app.core.time import now_local
from app.models import AccessStatus, AuthSession, User, UserRole
from app.services.session_service import (
    MAX_ACTIVE_SESSIONS,
    RETENTION_DAYS,
    SessionService,
    hash_token,
)
from tests.conftest import ADMIN, ANDREI, headers
from tests.test_sso import ANDREI_EMAIL, sign_in

REFRESH = "/v1/auth/refresh"
LOGOUT = "/v1/auth/logout"
ME = "/v1/users/me"


def login(client) -> dict:
    """Autentificarea SSO a lui Andrei; întoarce `AuthTokens`."""
    response = sign_in(client, ANDREI_EMAIL)
    assert response.status_code == 200
    return response.json()


def bearer(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['accessToken']}"}


def refresh(client, token: str):
    return client.post(REFRESH, json={"refreshToken": token})


def sessions(db) -> list[AuthSession]:
    db.expire_all()
    return list(db.scalars(select(AuthSession).order_by(AuthSession.id)))


# ---------- autentificarea creează sesiunea ----------
def test_login_creates_a_session_with_only_the_token_hash(client, db):
    tokens = login(client)
    [session] = sessions(db)
    assert session.user_id == ANDREI
    assert session.revoked_at is None
    assert decode_access_token(tokens["accessToken"])["sid"] == session.id
    # În baza de date este doar amprenta, nu token-ul.
    assert session.refresh_token_hash == hash_token(tokens["refreshToken"])
    assert tokens["refreshToken"] not in session.refresh_token_hash
    assert session.expires_at - session.last_used_at == timedelta(days=7)


# ---------- POST /auth/refresh ----------
def test_refresh_returns_new_tokens_and_rotates_the_refresh_token(client, db):
    first = login(client)
    response = refresh(client, first["refreshToken"])
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()

    assert body["tokenType"] == "Bearer"
    assert body["expiresIn"] == 3600
    assert body["user"]["id"] == ANDREI
    assert body["refreshToken"] != first["refreshToken"]
    # Aceeași sesiune, token nou.
    old_sid = decode_access_token(first["accessToken"])["sid"]
    assert decode_access_token(body["accessToken"])["sid"] == old_sid
    assert client.get(ME, headers=bearer(body)).status_code == 200

    [session] = sessions(db)
    assert session.refresh_token_hash == hash_token(body["refreshToken"])
    assert session.previous_token_hash == hash_token(first["refreshToken"])


def test_refresh_can_be_chained(client):
    tokens = login(client)
    for _ in range(3):
        response = refresh(client, tokens["refreshToken"])
        assert response.status_code == 200
        tokens = response.json()


def test_reusing_a_rotated_token_ends_the_session(client, db):
    first = login(client)
    second = refresh(client, first["refreshToken"]).json()

    reused = refresh(client, first["refreshToken"])
    assert reused.status_code == 401
    assert reused.json()["code"] == "REFRESH_TOKEN_REUSED"

    [session] = sessions(db)
    assert session.revoked_reason == "reuse"
    # Nici token-ul cel nou și nici token-ul de acces nu mai funcționează.
    assert refresh(client, second["refreshToken"]).json()["code"] == (
        "INVALID_REFRESH_TOKEN"
    )
    response = client.get(ME, headers=bearer(second))
    assert response.status_code == 401
    assert response.json()["code"] == "SESSION_ENDED"


def test_unknown_refresh_token_is_401(client):
    response = refresh(client, "token-inexistent")
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_REFRESH_TOKEN"
    assert response.headers["content-type"].startswith("application/problem+json")


def test_access_token_is_not_a_refresh_token(client):
    tokens = login(client)
    response = refresh(client, tokens["accessToken"][:256])
    assert response.status_code == 401


def test_expired_session_cannot_be_refreshed(client, db):
    tokens = login(client)
    [session] = sessions(db)
    session.expires_at = now_local() - timedelta(seconds=1)
    db.commit()
    response = refresh(client, tokens["refreshToken"])
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_REFRESH_TOKEN"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"refreshToken": ""},
        {"refreshToken": "x" * 257},
        {"refreshToken": 123},
        {"refreshToken": "abc", "userId": 4},
    ],
)
def test_invalid_refresh_body_is_rejected(client, body):
    assert client.post(REFRESH, json=body).status_code == 400


def test_refresh_needs_no_access_token(client):
    """Reînnoirea se face tocmai când token-ul de acces a expirat."""
    tokens = login(client)
    response = client.post(
        REFRESH,
        json={"refreshToken": tokens["refreshToken"]},
        headers={"Authorization": "Bearer expirat"},
    )
    assert response.status_code == 200


def test_suspended_account_cannot_refresh(client, db):
    """Suspendare direct în baza de date (fără API): reînnoirea o oprește."""
    tokens = login(client)
    db.get(User, ANDREI).access_status = AccessStatus.SUSPENDED
    db.commit()
    response = refresh(client, tokens["refreshToken"])
    assert response.status_code == 403
    assert response.json()["code"] == "ACCOUNT_SUSPENDED"
    [session] = sessions(db)
    assert session.revoked_reason == "suspended"


def test_suspending_from_admin_ends_all_sessions(client, db):
    tokens = login(client)
    login(client)
    response = client.patch(
        f"/v1/admin/users/{ANDREI}/access",
        json={"status": "suspended", "reason": "Comportament abuziv"},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200
    assert {s.revoked_reason for s in sessions(db)} == {"suspended"}

    # Reactivat: sesiunile vechi rămân încheiate (trebuie autentificare nouă).
    client.patch(
        f"/v1/admin/users/{ANDREI}/access",
        json={"status": "active", "reason": "Situație lămurită"},
        headers=headers(ADMIN),
    )
    assert refresh(client, tokens["refreshToken"]).status_code == 401
    assert client.get(ME, headers=bearer(tokens)).status_code == 401


def test_too_many_sessions_end_the_oldest(client, db):
    first = login(client)
    for _ in range(MAX_ACTIVE_SESSIONS):
        login(client)
    all_sessions = sessions(db)
    assert len(all_sessions) == MAX_ACTIVE_SESSIONS + 1
    assert [s.revoked_reason for s in all_sessions].count(None) == MAX_ACTIVE_SESSIONS
    assert all_sessions[0].revoked_reason == "limit"
    assert refresh(client, first["refreshToken"]).status_code == 401


# ---------- POST /auth/logout ----------
def test_logout_ends_the_current_session(client, db):
    tokens = login(client)
    other = login(client)  # alt dispozitiv

    response = client.post(LOGOUT, headers=bearer(tokens))
    assert response.status_code == 204
    assert response.content == b""

    # Token-ul de acces și cel de reînnoire ai sesiunii nu mai funcționează…
    response = client.get(ME, headers=bearer(tokens))
    assert response.status_code == 401
    assert response.json()["code"] == "SESSION_ENDED"
    assert refresh(client, tokens["refreshToken"]).status_code == 401
    # …iar cealaltă sesiune rămâne activă.
    assert client.get(ME, headers=bearer(other)).status_code == 200
    assert refresh(client, other["refreshToken"]).status_code == 200
    assert [s.revoked_reason for s in sessions(db)] == ["logout", None]


def test_logout_twice_is_401(client):
    tokens = login(client)
    assert client.post(LOGOUT, headers=bearer(tokens)).status_code == 204
    assert client.post(LOGOUT, headers=bearer(tokens)).status_code == 401


def test_logout_requires_authentication(client):
    assert client.post(LOGOUT).status_code == 401


def test_logout_with_a_token_without_session_is_204(client):
    """Token-urile fără `sid` (emise în afara unei sesiuni) nu au ce încheia."""
    assert client.post(LOGOUT, headers=headers(ANDREI)).status_code == 204


def test_access_token_with_a_foreign_session_is_401(client, db):
    tokens = login(client)
    sid = decode_access_token(tokens["accessToken"])["sid"]
    forged = create_access_token(ADMIN, UserRole.ADMINISTRATOR, sid)
    response = client.get(ME, headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401


def test_access_token_with_an_unknown_session_is_401(client):
    token = create_access_token(ANDREI, UserRole.STUDENT, 999_999)
    response = client.get(ME, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


# ---------- curățarea ----------
def test_old_ended_sessions_are_deleted(client, db):
    login(client)
    login(client)
    old, recent = sessions(db)
    old.revoked_at = now_local() - timedelta(days=RETENTION_DAYS + 1)
    old.revoked_reason = "logout"
    db.commit()

    assert SessionService(db).delete_old() == 1
    assert [s.id for s in sessions(db)] == [recent.id]
