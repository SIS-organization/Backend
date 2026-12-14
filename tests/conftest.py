"""Configurarea testelor.

Testele rulează pe un PostgreSQL real (aplicația folosește tipuri enum și
triggere PostgreSQL), într-o bază de date separată al cărei nume se termină în
`_test`. Schema se creează cu migrările Alembic (`alembic upgrade head`, ca la
o instalare nouă; KAN-88), iar datele de test din `database/seed.sql`.
"""

import os
import re
from datetime import datetime
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parent.parent


def _read_env_file_value(name: str) -> str | None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return None
    match = re.search(rf"^{name}=(.+)$", env_file.read_text(), re.MULTILINE)
    return match.group(1).strip() if match else None


def _test_database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL") or _read_env_file_value(
        "TEST_DATABASE_URL"
    )
    if not url:
        base = os.environ.get("DATABASE_URL") or _read_env_file_value("DATABASE_URL")
        if not base:
            pytest.exit("Setează DATABASE_URL (în .env) sau TEST_DATABASE_URL.")
        parsed = make_url(base)
        url = parsed.set(database=f"{parsed.database}_test").render_as_string(
            hide_password=False
        )
    if not make_url(url).database.endswith("_test"):
        pytest.exit("Baza de date pentru teste trebuie să se termine cu '_test'.")
    return url


TEST_URL = _test_database_url()
# Setat ÎNAINTE de importul aplicației, ca engine-ul să folosească baza de test.
os.environ["DATABASE_URL"] = TEST_URL
# Cheia JWT de test (minim 32 de caractere); .env-ul real nu este necesar.
os.environ.setdefault("JWT_SECRET", "cheie-jwt-doar-pentru-teste-" + "x" * 20)
# Fără procesul din fundal: testele trimit livrările explicit (KAN-84).
os.environ["NOTIFICATION_WORKER_ENABLED"] = "false"
# E-mailurile rămân simulate în teste, chiar dacă .env pornește SMTP-ul (KAN-49):
# testele nu trimit nimic real; cele pentru SMTP folosesc un server fals.
os.environ["EMAIL_MODE"] = "simulated"

from alembic import command as alembic_command  # noqa: E402
from alembic.config import Config as AlembicConfig  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import SessionLocal, engine  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Booking, BookingStatus, UserRole  # noqa: E402

# "Acum" fix în teste: luni, 7 ianuarie 2030, 09:00 (ora locală).
FAKE_NOW = datetime(2030, 1, 7, 9, 0)


@pytest.fixture(scope="session", autouse=True)
def database_schema():
    """Creează tabelele și datele de test o singură dată pe rulare."""
    dsn = TEST_URL.replace("postgresql+psycopg://", "postgresql://")
    # Baza de test pornește goală la fiecare rulare (numele ei se termină
    # obligatoriu cu `_test`, verificat mai sus): schema `public` se recreează.
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        conn.execute("CREATE SCHEMA public")
    # Structura: migrările Alembic, exact ca pe o bază nouă de dezvoltare.
    config = AlembicConfig(str(ROOT / "alembic.ini"))
    config.attributes["configure_logger"] = False
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        alembic_command.upgrade(config, "head")
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute((ROOT / "database" / "seed.sql").read_text(encoding="utf-8"))
        # Copia facilităților din seed: `clean_bookings` le readuce la aceste valori
        # după testele care le modifică (KAN-82).
        # Testele vechi rezervă gratuit (fără plată): prețurile din seed sunt 0.
        # Testele plăților setează prețurile de care au nevoie.
        conn.execute("UPDATE facilities SET full_price = 0, reduced_price = 0")
        conn.execute("DROP TABLE IF EXISTS test_seed_facilities")
        conn.execute("CREATE TABLE test_seed_facilities AS SELECT * FROM facilities")


@pytest.fixture(autouse=True)
def clean_bookings():
    """Fiecare test pornește fără rezervări, blocări, activități, incidente,
    preferințe salvate sau intrări în jurnal, cu facilitățile din seed (active,
    cu valorile inițiale; cele adăugate de teste se șterg).

    TRUNCATE nu declanșează triggerul care protejează jurnalul (acela e pe rând).
    """
    with SessionLocal() as db:
        db.execute(
            text(
                "TRUNCATE monthly_report_emails, facility_reports, facility_ratings, "
                "refunds, payments, admin_preferences, "
                "notification_preferences, audit_log, "
                "notifications, "
                "waitlist_entries, bookings, blocked_slots, incidents, "
                "university_activities, auth_sessions, push_devices "
                "RESTART IDENTITY CASCADE"
            )
        )
        db.execute(
            text(
                "DELETE FROM facilities "
                "WHERE id NOT IN (SELECT id FROM test_seed_facilities)"
            )
        )
        db.execute(
            text(
                "UPDATE facilities f SET name = s.name, type = s.type, "
                "capacity = s.capacity, location = s.location, "
                "description = s.description, image_url = s.image_url, "
                "sports = s.sports, amenities = s.amenities, "
                "opening_time = s.opening_time, closing_time = s.closing_time, "
                "full_price = s.full_price, reduced_price = s.reduced_price, "
                "is_active = true FROM test_seed_facilities s WHERE f.id = s.id"
            )
        )
        db.execute(
            text("UPDATE users SET access_status = 'active', last_login_at = NULL")
        )
        db.commit()


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr("app.services.booking_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.facility_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.waitlist_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.waitlist_offers.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.audit_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.activity_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.incident_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.schedule_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr(
        "app.services.admin_booking_service.now_local", lambda: FAKE_NOW
    )
    monkeypatch.setattr("app.routers.admin_bookings_router.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.admin_user_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.routers.admin_users_router.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr(
        "app.services.admin_facility_service.now_local", lambda: FAKE_NOW
    )
    monkeypatch.setattr("app.services.report_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr(
        "app.services.notification_delivery_service.now_local", lambda: FAKE_NOW
    )
    monkeypatch.setattr("app.services.payment_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.payment_flow_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.routers.user_router.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.booking_notices.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.notification_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.rating_service.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr(
        "app.services.facility_report_service.now_local", lambda: FAKE_NOW
    )
    monkeypatch.setattr(
        "app.services.monthly_report_service.now_local", lambda: FAKE_NOW
    )
    monkeypatch.setattr("app.routers.admin_reports_router.now_local", lambda: FAKE_NOW)
    monkeypatch.setattr("app.services.quick_cancel_service.now_local", lambda: FAKE_NOW)


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


# Ids din seed.sql
ANDREI, DARIA, ELENA, ADMIN, VLAD = 1, 2, 3, 4, 5
TEREN, FITNESS, BAZIN, SALA = 1, 2, 3, 4


ROLE_OF = {
    ANDREI: UserRole.STUDENT,
    DARIA: UserRole.STUDENT,
    ELENA: UserRole.PROFESSOR,
    ADMIN: UserRole.ADMINISTRATOR,
    VLAD: UserRole.EXTERNAL,
}


def headers(user_id: int) -> dict[str, str]:
    """Antetul `Authorization: Bearer <JWT>` al unui utilizator din seed.

    Un id care nu există în baza de date primește tot un token semnat corect,
    dar serverul îl respinge cu 401 (utilizator necunoscut).
    """
    token = create_access_token(user_id, ROLE_OF.get(user_id, UserRole.STUDENT))
    return {"Authorization": f"Bearer {token}"}


def slot(day: int = 8, hour: int = 10) -> dict[str, str]:
    """Un interval de 1 oră pe ianuarie 2030 (cu offset +02:00)."""
    return {
        "startTime": f"2030-01-{day:02d}T{hour:02d}:00:00+02:00",
        "endTime": f"2030-01-{day:02d}T{hour + 1:02d}:00:00+02:00",
    }


def make_booking(
    db,
    user_id: int = ANDREI,
    facility_id: int = TEREN,
    start: datetime = datetime(2030, 1, 8, 10),
    status: BookingStatus = BookingStatus.CONFIRMED,
) -> Booking:
    """Inserează direct o rezervare în DB (ocolește regulile)."""
    booking = Booking(
        user_id=user_id,
        facility_id=facility_id,
        start_time=start,
        end_time=start.replace(hour=start.hour + 1),
        status=status,
    )
    db.add(booking)
    db.commit()
    return booking
