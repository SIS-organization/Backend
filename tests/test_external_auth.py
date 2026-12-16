import re
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.core.security import EMAIL_VERIFICATION, encode_token
from app.models import AccessStatus, AuthSession, User, UserRole
from app.services.external_auth_service import EMAIL_VERIFICATION_TTL
from app.services.notification_senders import DeliveryError

REGISTER = "/v1/auth/external/register"
LOGIN = "/v1/auth/external/login"
VERIFY = "/v1/auth/external/verify-email"
EMAIL = "vlad.external@example.com"
PASSWORD = "ParolaExterna123"


@pytest.fixture(autouse=True)
def remove_external_users(db):
    yield
    db.rollback()
    db.execute(text("DELETE FROM auth_sessions WHERE user_id > 5"))
    db.execute(text("DELETE FROM users WHERE id > 5"))
    db.commit()


def register(client, **overrides):
    body = {
        "name": "Vlad Ciobanu",
        "email": EMAIL,
        "password": PASSWORD,
        "acceptTerms": True,
        **overrides,
    }
    return client.post(REGISTER, json=body)


def login(client, email=EMAIL, password=PASSWORD):
    return client.post(LOGIN, json={"email": email, "password": password})


def test_external_registration_verifies_email_then_uses_shared_session(
    client, db, monkeypatch
):
    sent = []
    monkeypatch.setattr(
        "app.services.external_auth_service.send_email",
        lambda message: sent.append(message) or True,
    )

    response = register(client)
    assert response.status_code == 201
    assert response.json()["emailVerificationRequired"] is True
    user = db.get(User, response.json()["userId"])
    assert user is not None
    assert (user.first_name, user.last_name, user.role) == (
        "Vlad",
        "Ciobanu",
        UserRole.EXTERNAL,
    )
    assert user.access_status == AccessStatus.UNVERIFIED
    assert len(sent) == 1

    body = sent[0].get_body(preferencelist=("plain",)).get_content()
    token = re.search(r"/verifica-email\?token=([^\s]+)", body).group(1)
    assert login(client).status_code == 403
    assert login(client).json()["code"] == "EMAIL_NOT_VERIFIED"

    verified = client.post(VERIFY, json={"token": token})
    assert verified.status_code == 204
    db.refresh(user)
    assert user.access_status == AccessStatus.ACTIVE

    authenticated = login(client)
    assert authenticated.status_code == 200
    assert authenticated.headers["Cache-Control"] == "no-store"
    tokens = authenticated.json()
    assert tokens["user"]["role"] == "external"
    assert tokens["accessToken"] and tokens["refreshToken"]
    assert len(db.query(AuthSession).filter_by(user_id=user.id).all()) == 1

    refreshed = client.post(
        "/v1/auth/refresh", json={"refreshToken": tokens["refreshToken"]}
    )
    assert refreshed.status_code == 200


def test_external_registration_rejects_duplicate_and_unaccepted_terms(
    client, monkeypatch
):
    monkeypatch.setattr("app.services.external_auth_service.send_email", lambda _: True)
    assert register(client).status_code == 201
    assert register(client, password="AltaParola123").json()["code"] == (
        "EMAIL_ALREADY_REGISTERED"
    )

    invalid_terms = register(
        client,
        email="another@example.com",
        acceptTerms=False,
    )
    assert invalid_terms.status_code == 400
    assert invalid_terms.json()["code"] == "VALIDATION_ERROR"

    invalid_password = register(
        client,
        email="another@example.com",
        password=" " * 10,
    )
    assert invalid_password.status_code == 400
    assert invalid_password.json()["code"] == "VALIDATION_ERROR"


def test_external_registration_rejects_institutional_addresses(client):
    response = register(client, email="ion@student.usv.ro")
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_external_verification_rejects_invalid_and_expired_tokens(client):
    invalid = client.post(VERIFY, json={"token": "not-a-token"})
    assert invalid.status_code == 400
    assert invalid.json()["code"] == "INVALID_EMAIL_VERIFICATION_TOKEN"

    expired_token = encode_token(
        EMAIL_VERIFICATION,
        {"sub": "999"},
        EMAIL_VERIFICATION_TTL,
        expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    expired = client.post(VERIFY, json={"token": expired_token})
    assert expired.status_code == 410
    assert expired.json()["code"] == "EMAIL_VERIFICATION_EXPIRED"


def test_external_registration_surfaces_mail_delivery_failure(client, db, monkeypatch):
    def fail(_message):
        raise DeliveryError("SMTP error")

    monkeypatch.setattr("app.services.external_auth_service.send_email", fail)
    response = register(client)
    assert response.status_code == 503
    assert response.json()["code"] == "EMAIL_DELIVERY_FAILED"
    assert db.query(User).filter_by(email=EMAIL).first() is None


def test_external_registration_does_not_claim_simulated_email_was_sent(
    client, db, monkeypatch
):
    monkeypatch.setattr(
        "app.services.external_auth_service.send_email", lambda _: False
    )
    response = register(client)
    assert response.status_code == 503
    assert response.json()["code"] == "EMAIL_DELIVERY_DISABLED"
    assert db.query(User).filter_by(email=EMAIL).first() is None


def test_external_login_does_not_authenticate_usv_accounts(client):
    response = login(
        client,
        email="andrei.munteanu@student.usv.ro",
        password="orice-parola",
    )
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_CREDENTIALS"
