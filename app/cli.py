"""Comenzi de administrare, rulate pe server din folderul proiectului.

    python -m app.cli seteaza-parola <email>

Setează (sau schimbă) parola cu care contul intră din pagina „Cont USV” a
frontend-ului (`POST /auth/login`). Este singura cale prin care un administrator
primește parolă: din aplicație nu se poate crea un cont de administrator și nici
nu se poate pune parolă pe un cont existent. Cine rulează comanda are deja acces
la server și la baza de date.

Parola se citește de la tastatură, fără să fie afișată, și se cere de două ori.
Nu se primește ca argument, ca să nu rămână în istoricul terminalului. Pentru
administratori parola are cel puțin 12 caractere (pentru ceilalți, 8).

La schimbarea parolei se încheie toate sesiunile deschise ale contului, iar
blocarea după parole greșite se resetează.
"""

import argparse
import getpass
import sys

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.passwords import hash_password
from app.models import User, UserRole
from app.services.session_service import SessionService

MIN_LENGTH = 8
MIN_LENGTH_ADMIN = 12
MAX_LENGTH = 128
# Motivul încheierii sesiunilor (coloana `auth_sessions.revoked_reason`).
REASON_PASSWORD = "password_changed"


class CliError(Exception):
    """O eroare afișată utilizatorului comenzii (fără traceback)."""


def check_password(user: User, password: str) -> None:
    """Regulile parolei; ridică `CliError` cu motivul."""
    minimum = MIN_LENGTH_ADMIN if user.role == UserRole.ADMINISTRATOR else MIN_LENGTH
    if len(password) < minimum:
        raise CliError(f"Parola trebuie să aibă cel puțin {minimum} caractere.")
    if len(password) > MAX_LENGTH:
        raise CliError(f"Parola poate avea cel mult {MAX_LENGTH} de caractere.")
    if not password.strip():
        raise CliError("Parola nu poate conține doar spații.")


def find_user(db: Session, email: str) -> User:
    """Contul cu această adresă (fără diferență între litere mari și mici)."""
    user = db.scalars(
        select(User).where(func.lower(User.email) == email.strip().lower())
    ).first()
    if user is None:
        raise CliError(f"Nu există niciun cont cu adresa {email.strip()}.")
    if user.role == UserRole.EXTERNAL:
        raise CliError("Conturile de public extern au propria autentificare.")
    return user


def set_password(db: Session, email: str, password: str) -> User:
    """Setează parola contului, încheie sesiunile lui și face commit."""
    user = find_user(db, email)
    check_password(user, password)
    user.password_hash = hash_password(password)
    user.failed_login_attempts = 0
    user.login_locked_until = None
    SessionService(db).revoke_all(user.id, REASON_PASSWORD)
    db.commit()
    return user


def _read_password() -> str:
    """Parola de la tastatură, de două ori (nu apare pe ecran)."""
    first = getpass.getpass("Parola nouă: ")
    if getpass.getpass("Repetă parola: ") != first:
        raise CliError("Parolele nu sunt la fel.")
    return first


def main(argv: list[str] | None = None) -> int:
    """Punctul de intrare; întoarce codul de ieșire (0 = reușit)."""
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    set_cmd = commands.add_parser(
        "seteaza-parola", help="setează parola de autentificare a unui cont"
    )
    set_cmd.add_argument("email", help="adresa contului (ex. admin@usm.ro)")
    args = parser.parse_args(argv)

    try:
        with SessionLocal() as db:
            # Contul se verifică înainte de a cere parola.
            find_user(db, args.email)
            user = set_password(db, args.email, _read_password())
            print(f"Parola a fost setată pentru {user.email} ({user.role.value}).")
    except CliError as exc:
        print(f"Eroare: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
