"""Pornirea backend-ului în containerul Docker (KAN-89).

Pașii, la fiecare pornire a containerului:
  1. așteaptă baza de date (containerul PostgreSQL pornește în paralel);
  2. aplică migrările Alembic (`alembic upgrade head`): pe o bază goală creează
     toată schema, pe una existentă aplică doar ce lipsește;
  3. încarcă datele de test (`database/seed.sql`) DOAR dacă nu există încă
     niciun utilizator, deci repornirile nu dublează și nu șterg date;
  4. pornește serverul (uvicorn) pe portul 8000.

Scris în Python, nu ca script shell: pe Windows, Git poate schimba capetele de
rând ale unui `.sh` (CRLF) și containerul nu ar mai porni.
"""

import os
import sys
import time
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parent.parent
WAIT_SECONDS = 60


def _dsn() -> str:
    """Adresa bazei pentru psycopg (fără sufixul SQLAlchemy `+psycopg`)."""
    return os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")


def wait_for_database() -> None:
    """Încearcă să se conecteze până răspunde baza (cel mult WAIT_SECONDS)."""
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            with psycopg.connect(_dsn(), connect_timeout=3):
                return
        except psycopg.OperationalError:
            if time.monotonic() > deadline:
                print("Baza de date nu răspunde. Oprire.", file=sys.stderr)
                raise
            print("Aștept baza de date...", flush=True)
            time.sleep(2)


def apply_migrations() -> None:
    """`alembic upgrade head`, cu configurarea din alembic.ini."""
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")


def seed_if_empty() -> None:
    """Datele de test, doar pe o bază fără utilizatori (prima pornire)."""
    with psycopg.connect(_dsn(), autocommit=True) as conn:
        users = conn.execute("SELECT count(*) FROM users").fetchone()[0]
        if users:
            print(f"Datele există deja ({users} utilizatori); seed-ul nu se rulează.")
            return
        print("Încarc datele de test (database/seed.sql)...", flush=True)
        seed = (ROOT / "database" / "seed.sql").read_text(encoding="utf-8")
        conn.execute(seed)


def main() -> None:
    """Pregătește baza, apoi înlocuiește procesul curent cu serverul."""
    wait_for_database()
    apply_migrations()
    seed_if_empty()
    os.execvp(
        "uvicorn",
        ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"],
    )


if __name__ == "__main__":
    main()
