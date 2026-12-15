"""Contul USV cu e-mail și parolă: `POST /auth/register` și `POST /auth/login`.

Forma răspunsului este cea citită de pagina „Cont USV” din frontend: `token` și
`user` (`id`, `name`, `role`), plus token-urile din `AuthTokens`.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.cli import set_password
from app.core.passwords import hash_password, is_password_hash, verify_password
from app.core.security import decode_access_token
from app.core.time import now_local
from app.models import AccessStatus, AuthSession, User, UserRole
from app.services.password_auth_service import LOCK_MINUTES, MAX_FAILED_ATTEMPTS
from tests.conftest import ADMIN, ANDREI

REGISTER = "/v1/auth/register"
LOGIN = "/v1/auth/login"
EMAIL = "ion.popescu@student.usv.ro"
PASSWORD = "ParolaBuna123"


def register(client, **overrides):
    body = {
        "email": EMAIL,
        "password": PASSWORD,
        "firstName": "Ion",
        "lastName": "Popescu",
        **overrides,
    }
    return client.post(REGISTER, json=body)


def login(client, email=EMAIL, password=PASSWORD):
    return client.post(LOGIN, json={"email": email, "password": password})


def user_by_email(db, email) -> User:
    db.expire_all()
    return db.scalars(select(User).where(User.email == email)).one()


@pytest.fixture(autouse=True)
def remove_registered_users(db):
    """Conturile create aici se șterg după fiecare test (seed-ul rămâne)."""
    yield
    db.rollback()
    db.execute(User.__table__.delete().where(User.id > 5))
    db.execute(
        User.__table__.update()
        .where(User.id <= 5)
        .values(failed_login_attempts=0, login_locked_until=None)
    )
    db.commit()


# ---------- parolele ----------
def test_password_hash_is_salted_scrypt():
    first, second = hash_password(PASSWORD), hash_password(PASSWORD)
    assert first != second  # sare diferită
    assert is_password_hash(first) and PASSWORD not in first
    assert verify_password(PASSWORD, first)
    assert not verify_password("altaParola1", first)


@pytest.mark.parametrize("stored", ["!sso-fara-parola", "!seed-fara-login", "scrypt$x"])
def test_markers_never_match_a_password(stored):
    assert not verify_password(stored, stored)


# ---------- POST /auth/register ----------
def test_register_creates_a_student_and_signs_in(client, db):
    response = register(client)
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    # Ce citește frontend-ul: `token` și `user` cu `id`, `name`, `role`.
    assert body["token"] == body["accessToken"]
    assert body["user"]["name"] == "Ion Popescu"
    assert body["user"]["role"] == "student"
    assert body["refreshToken"] and body["tokenType"] == "Bearer"

    user = user_by_email(db, EMAIL)
    assert user.role == UserRole.STUDENT
    assert is_password_hash(user.password_hash)
    assert PASSWORD not in user.password_hash
    assert decode_access_token(body["token"])["sub"] == str(user.id)
    me = client.get(
        "/v1/users/me", headers={"Authorization": f"Bearer {body['token']}"}
    )
    assert me.status_code == 200 and me.json()["email"] == EMAIL


def test_register_with_staff_address_is_professor(client):
    body = register(client, email="Maria.Ionescu@USM.ro").json()
    assert body["user"]["role"] == "professor"
    assert body["user"]["email"] == "maria.ionescu@usm.ro"


def test_existing_account_cannot_be_claimed(client, db):
    """Andrei are cont (din SSO / seed); fără confirmare pe e-mail, nimeni nu-i
    poate pune o parolă."""
    before = user_by_email(db, "andrei.munteanu@student.usv.ro").password_hash
    response = register(client, email="Andrei.Munteanu@student.usv.ro")
    assert response.status_code == 409
    assert response.json()["code"] == "EMAIL_ALREADY_REGISTERED"
    assert user_by_email(db, "andrei.munteanu@student.usv.ro").password_hash == before


def test_registering_twice_is_409(client):
    assert register(client).status_code == 201
    assert register(client, password="AltaParola99").status_code == 409


@pytest.mark.parametrize(
    "overrides",
    [
        {"email": "ion@gmail.com"},
        {"email": "ion@usv.ro"},
        {"email": "ion popescu@student.usv.ro"},
        {"email": "ion@student.usv.ro.evil.com"},
        {"password": "scurta1"},
        {"password": " " * 10},
        {"password": "x" * 129},
        {"firstName": "  "},
        {"lastName": "x" * 51},
        {"role": "administrator"},
    ],
)
def test_invalid_registration_is_400(client, db, overrides):
    response = register(client, **overrides)
    assert response.status_code == 400
    assert db.scalars(select(User).where(User.id > 5)).first() is None


# ---------- POST /auth/login ----------
def test_login_after_register(client, db):
    register(client)
    response = login(client, email="  ION.POPESCU@student.usv.ro ")
    assert response.status_code == 200
    body = response.json()
    assert body["token"] == body["accessToken"]
    assert body["user"]["role"] == "student"
    # O sesiune nouă (pe lângă cea de la înregistrare), cu reînnoire.
    sessions = db.scalars(select(AuthSession)).all()
    assert len(sessions) == 2
    refreshed = client.post(
        "/v1/auth/refresh", json={"refreshToken": body["refreshToken"]}
    )
    assert refreshed.status_code == 200
    assert user_by_email(db, EMAIL).last_login_at is not None


@pytest.mark.parametrize(
    ("email", "password"),
    [
        (EMAIL, "ParolaGresita1"),  # parolă greșită
        ("nimeni@student.usv.ro", PASSWORD),  # cont inexistent
        ("andrei.munteanu@student.usv.ro", "!seed-fara-login"),  # cont fără parolă
        ("andrei.munteanu@student.usv.ro", PASSWORD),
    ],
)
def test_wrong_credentials_get_the_same_401(client, email, password):
    register(client)
    response = login(client, email, password)
    assert response.status_code == 401
    assert response.json()["code"] == "INVALID_CREDENTIALS"
    assert "accessToken" not in response.json()


def test_too_many_wrong_passwords_lock_the_account(client, db):
    register(client)
    for _ in range(MAX_FAILED_ATTEMPTS):
        assert login(client, password="ParolaGresita1").status_code == 401

    # Blocat: nici parola corectă nu mai merge.
    response = login(client)
    assert response.status_code == 429
    assert response.json()["code"] == "LOGIN_LOCKED"
    assert 0 < response.json()["extensions"]["retryAfterSeconds"] <= LOCK_MINUTES * 60

    # După expirarea blocării, parola corectă funcționează și resetează contorul.
    user = user_by_email(db, EMAIL)
    user.login_locked_until = now_local() - timedelta(seconds=1)
    db.commit()
    assert login(client).status_code == 200
    user = user_by_email(db, EMAIL)
    assert user.failed_login_attempts == 0


def test_successful_login_resets_the_counter(client, db):
    register(client)
    for _ in range(MAX_FAILED_ATTEMPTS - 1):
        login(client, password="ParolaGresita1")
    assert login(client).status_code == 200
    assert user_by_email(db, EMAIL).failed_login_attempts == 0
    assert login(client, password="ParolaGresita1").status_code == 401


def test_suspended_account_cannot_log_in(client, db):
    register(client)
    user = user_by_email(db, EMAIL)
    user.access_status = AccessStatus.SUSPENDED
    db.commit()
    response = login(client)
    assert response.status_code == 403
    assert response.json()["code"] == "ACCOUNT_SUSPENDED"


def test_administrator_logs_in_with_the_password_set_from_the_cli(client, db):
    """Administratorul primește parola doar din `python -m app.cli`, apoi intră din
    aceeași pagină ca ceilalți și ajunge la zona de administrare."""
    assert login(client, "admin@usm.ro", "ParolaAdmin2026!").status_code == 401
    set_password(db, "admin@usm.ro", "ParolaAdmin2026!")

    response = login(client, "Admin@USM.ro", "ParolaAdmin2026!")
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["role"] == "administrator"
    auth = {"Authorization": f"Bearer {body['token']}"}
    assert client.get("/v1/admin/users", headers=auth).status_code == 200
    assert login(client, "admin@usm.ro", "ParolaGresita1").status_code == 401
    db.expire_all()
    admin = db.get(User, ADMIN)
    admin.password_hash = "!seed-fara-login"
    db.commit()


def test_nobody_can_register_as_administrator(client, db):
    """Înregistrarea dă doar rolul din adresă; adresa administratorului e ocupată."""
    assert register(client, email="admin@usm.ro").status_code == 409
    body = register(client, email="alt.admin@usm.ro").json()
    assert body["user"]["role"] == "professor"


@pytest.mark.parametrize(
    "body",
    [
        {"email": EMAIL},
        {"password": PASSWORD},
        {"email": "", "password": PASSWORD},
        {"email": EMAIL, "password": "x" * 129},
        {"email": EMAIL, "password": PASSWORD, "role": "administrator"},
    ],
)
def test_invalid_login_body_is_400(client, body):
    assert client.post(LOGIN, json=body).status_code == 400


def test_sso_users_are_unaffected(client, db):
    """Contul lui Andrei rămâne fără parolă locală și intră în continuare prin SSO."""
    from tests.test_sso import ANDREI_EMAIL, sign_in

    assert sign_in(client, ANDREI_EMAIL).status_code == 200
    assert not is_password_hash(db.get(User, ANDREI).password_hash)
