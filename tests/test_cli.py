"""`python -m app.cli seteaza-parola <email>`: parola setată din linia de comandă."""

import pytest
from sqlalchemy import select

from app import cli
from app.core.passwords import is_password_hash, verify_password
from app.models import AuthSession, User
from tests.conftest import ADMIN, ANDREI
from tests.test_password_auth import login
from tests.test_sso import ANDREI_EMAIL, sign_in


@pytest.fixture(autouse=True)
def restore_passwords(db):
    """Conturile din seed redevin fără parolă după fiecare test."""
    yield
    db.rollback()
    db.execute(
        User.__table__.update()
        .where(User.id <= 5)
        .values(password_hash="!seed-fara-login", failed_login_attempts=0)
    )
    db.commit()


def run(monkeypatch, capsys, argv, *passwords):
    """Rulează comanda cu parolele „tastate” în ordine."""
    answers = iter(passwords)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    code = cli.main(argv)
    out = capsys.readouterr()
    return code, out.out + out.err


def test_sets_the_password_of_an_administrator(monkeypatch, capsys, client, db):
    code, output = run(
        monkeypatch,
        capsys,
        ["seteaza-parola", "Admin@USM.ro"],
        "ParolaAdmin2026!",
        "ParolaAdmin2026!",
    )
    assert code == 0
    assert "admin@usm.ro (administrator)" in output
    assert "ParolaAdmin2026!" not in output
    db.expire_all()
    stored = db.get(User, ADMIN).password_hash
    assert is_password_hash(stored) and verify_password("ParolaAdmin2026!", stored)
    assert login(client, "admin@usm.ro", "ParolaAdmin2026!").status_code == 200


def test_administrator_password_needs_twelve_characters(monkeypatch, capsys, db):
    code, output = run(
        monkeypatch,
        capsys,
        ["seteaza-parola", "admin@usm.ro"],
        "Scurta12345",
        "Scurta12345",
    )
    assert code == 1 and "12 caractere" in output
    db.expire_all()
    assert not is_password_hash(db.get(User, ADMIN).password_hash)


def test_student_password_needs_eight_characters(monkeypatch, capsys, client):
    code, _ = run(
        monkeypatch, capsys, ["seteaza-parola", ANDREI_EMAIL], "Parola12", "Parola12"
    )
    assert code == 0
    assert login(client, ANDREI_EMAIL, "Parola12").json()["user"]["id"] == ANDREI


def test_passwords_must_match(monkeypatch, capsys, db):
    code, output = run(
        monkeypatch,
        capsys,
        ["seteaza-parola", ANDREI_EMAIL],
        "ParolaBuna1",
        "AltaParola1",
    )
    assert code == 1 and "nu sunt la fel" in output
    db.expire_all()
    assert not is_password_hash(db.get(User, ANDREI).password_hash)


@pytest.mark.parametrize(
    ("email", "message"),
    [
        ("nimeni@usm.ro", "Nu există niciun cont"),
        ("vlad.ciobanu@example.com", "public extern"),
    ],
)
def test_unknown_or_external_account_is_refused(monkeypatch, capsys, email, message):
    code, output = run(monkeypatch, capsys, ["seteaza-parola", email])
    assert code == 1 and message in output


def test_changing_the_password_ends_open_sessions(monkeypatch, capsys, client, db):
    tokens = sign_in(client, ANDREI_EMAIL).json()
    code, _ = run(
        monkeypatch,
        capsys,
        ["seteaza-parola", ANDREI_EMAIL],
        "ParolaNoua123",
        "ParolaNoua123",
    )
    assert code == 0
    db.expire_all()
    assert {s.revoked_reason for s in db.scalars(select(AuthSession))} == {
        "password_changed"
    }
    me = client.get(
        "/v1/users/me", headers={"Authorization": f"Bearer {tokens['accessToken']}"}
    )
    assert me.status_code == 401


def test_lock_is_reset(monkeypatch, capsys, client, db):
    from datetime import timedelta

    from app.core.time import now_local

    admin = db.get(User, ADMIN)
    admin.login_locked_until = now_local() + timedelta(minutes=10)
    db.commit()
    run(
        monkeypatch,
        capsys,
        ["seteaza-parola", "admin@usm.ro"],
        "ParolaAdmin2026!",
        "ParolaAdmin2026!",
    )
    assert login(client, "admin@usm.ro", "ParolaAdmin2026!").status_code == 200
