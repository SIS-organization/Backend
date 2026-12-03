"""Tabelele pentru administrare (KAN-13): activități, incidente și jurnalul de acțiuni.

Verificăm direct regulile din baza de date (CHECK-uri, valori implicite, triggere),
pentru că ele protejează datele indiferent de codul care scrie în tabele.
"""

from datetime import date, datetime

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.models import (
    ActivityStatus,
    ActivityType,
    AuditEventType,
    AuditLogEntry,
    BlockedSlot,
    BlockReason,
    Incident,
    IncidentStatus,
    IncidentType,
    Notification,
    NotificationCategory,
    RecurrenceFrequency,
    UniversityActivity,
)
from tests.conftest import ADMIN, ANDREI, ROOT, SALA, TEREN, TEST_URL, headers

START = datetime(2030, 1, 8, 10)
END = datetime(2030, 1, 8, 12)
BEFORE_START = datetime(2030, 1, 8, 9)


def make_activity(db, **overrides) -> UniversityActivity:
    """O activitate validă; `overrides` schimbă doar câmpurile testate."""
    values = {
        "name": "Curs de baschet",
        "type": ActivityType.COURSE,
        "facility_id": SALA,
        "organizer": "FEFS · Secretariat",
        "start_time": START,
        "end_time": END,
        "created_by_user_id": ADMIN,
    }
    activity = UniversityActivity(**{**values, **overrides})
    db.add(activity)
    db.commit()
    return activity


def make_incident(db, **overrides) -> Incident:
    """Un incident valid; `overrides` schimbă doar câmpurile testate."""
    values = {
        "facility_id": TEREN,
        "type": IncidentType.REPAIR,
        "public_reason": "Reparație la instalația de iluminat.",
        "start_time": START,
        "end_time": END,
        "created_by_user_id": ADMIN,
    }
    incident = Incident(**{**values, **overrides})
    db.add(incident)
    db.commit()
    return incident


def rejected(db, create) -> None:
    """`create` e respins de un CHECK din DB; sesiunea rămâne utilizabilă."""
    with pytest.raises(IntegrityError):
        create()
    db.rollback()


# ---------- tipurile enumerate sunt la fel în Python și în PostgreSQL ----------


@pytest.mark.parametrize(
    ("enum_class", "pg_name"),
    [
        (ActivityType, "activity_type"),
        (ActivityStatus, "activity_status"),
        (RecurrenceFrequency, "recurrence_frequency"),
        (IncidentType, "incident_type"),
        (IncidentStatus, "incident_status"),
        (AuditEventType, "audit_event_type"),
    ],
)
def test_python_enums_match_postgres(db, enum_class, pg_name):
    labels = db.execute(
        text(
            "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
            "WHERE t.typname = :name ORDER BY e.enumsortorder"
        ),
        {"name": pg_name},
    ).scalars()
    assert list(labels) == [member.value for member in enum_class]


# ---------- university_activities ----------


def test_activity_defaults_and_code(db):
    activity = make_activity(db)
    db.refresh(activity)
    assert activity.status is ActivityStatus.PUBLISHED
    assert activity.recurrence is RecurrenceFrequency.NONE
    assert activity.recurrence_until is None
    assert activity.code == f"ACT-{activity.id}"
    assert activity.created_at is not None


def test_weekly_activity_needs_last_day(db):
    make_activity(
        db, recurrence=RecurrenceFrequency.WEEKLY, recurrence_until=date(2030, 2, 26)
    )
    rejected(db, lambda: make_activity(db, recurrence=RecurrenceFrequency.WEEKLY))
    # ultima zi nu poate fi înaintea primei apariții
    rejected(
        db,
        lambda: make_activity(
            db, recurrence=RecurrenceFrequency.WEEKLY, recurrence_until=date(2030, 1, 7)
        ),
    )
    # o activitate fără repetare nu are ultima zi
    rejected(db, lambda: make_activity(db, recurrence_until=date(2030, 2, 26)))


@pytest.mark.parametrize(
    "overrides",
    [
        {"end_time": START},  # interval gol
        {"end_time": datetime(2030, 1, 8, 9)},  # se termină înainte să înceapă
        {"name": "  A "},  # sub 3 caractere
        {"organizer": "   "},
        {"status": ActivityStatus.CANCELLED},  # anulată fără momentul anulării
        {"cancelled_at": START},  # publicată, dar cu moment de anulare
    ],
)
def test_invalid_activity_is_rejected(db, overrides):
    rejected(db, lambda: make_activity(db, **overrides))


def test_activity_occurrence_blocks_the_public_calendar(client, db):
    """O apariție a activității e un `BlockedSlot`: calendarul nu o mai oferă."""
    activity = make_activity(db)
    db.add(
        BlockedSlot(
            facility_id=SALA,
            created_by_user_id=ADMIN,
            start_time=START,
            end_time=END,
            reason=BlockReason.UNIVERSITY_COURSE,
            activity_id=activity.id,
        )
    )
    db.commit()
    response = client.get(
        f"/v1/facilities/{SALA}/availability",
        params={"from": "2030-01-08", "to": "2030-01-08"},
        headers=headers(ANDREI),
    )
    slots = {s["startTime"][11:16]: s for s in response.json()["days"][0]["slots"]}
    assert slots["10:00"]["status"] == "university_course"
    assert slots["11:00"]["bookable"] is False
    assert slots["12:00"]["status"] == "free"


# ---------- incidents ----------


def test_incident_defaults_and_code(db):
    incident = make_incident(db)
    db.refresh(incident)
    assert incident.status is IncidentStatus.ACTIVE
    assert incident.notify_channels == ["sms", "push", "email"]
    assert (
        incident.affected_bookings,
        incident.quotas_refunded,
        incident.notified_users,
    ) == (0, 0, 0)
    assert incident.code == f"INC-{incident.id}"


@pytest.mark.parametrize(
    "overrides",
    [
        {"end_time": START},
        {"public_reason": " Ups "},  # sub 5 caractere
        {"notify_channels": ["email", "fax"]},  # canal necunoscut
        {"affected_bookings": -1},
        {"affected_bookings": 1, "quotas_refunded": 2},  # cote > rezervări
        {"status": IncidentStatus.REOPENED_EARLY},  # deblocat fără detalii
        {"reopened_at": START},  # detalii de deblocare, dar tot activ
    ],
)
def test_invalid_incident_is_rejected(db, overrides):
    rejected(db, lambda: make_incident(db, **overrides))


def reopen(**overrides) -> dict:
    """O deblocare anticipată validă: de la 11:00, în interiorul perioadei."""
    return {
        "status": IncidentStatus.REOPENED_EARLY,
        "reopened_at": datetime(2030, 1, 8, 10, 45),
        "reopened_from": datetime(2030, 1, 8, 11),
        "reopened_by_user_id": ADMIN,
        **overrides,
    }


def test_early_reopen_must_be_complete_and_inside_the_period(db):
    incident = make_incident(db, **reopen())
    assert incident.status is IncidentStatus.REOPENED_EARLY
    rejected(db, lambda: make_incident(db, **reopen(reopened_by_user_id=None)))
    rejected(db, lambda: make_incident(db, **reopen(reopened_from=END)))
    rejected(db, lambda: make_incident(db, **reopen(reopened_from=BEFORE_START)))
    # De la început: blocarea este ridicată în întregime (KAN-58).
    assert make_incident(db, **reopen(reopened_from=START)).reopened_from == START


# ---------- blocked_slots și notifications ----------


def test_blocked_slot_has_at_most_one_source(db):
    activity = make_activity(db)
    incident = make_incident(db)

    def both():
        db.add(
            BlockedSlot(
                facility_id=TEREN,
                created_by_user_id=ADMIN,
                start_time=START,
                end_time=END,
                reason=BlockReason.REPAIR,
                activity_id=activity.id,
                incident_id=incident.id,
            )
        )
        db.commit()

    rejected(db, both)


def test_notification_can_point_to_an_incident(db):
    incident = make_incident(db)
    notification = Notification(
        user_id=ANDREI,
        category=NotificationCategory.MAINTENANCE,
        title="Terenul este închis",
        body="Rezervarea ta a fost anulată; cota a fost restituită.",
        incident_id=incident.id,
    )
    db.add(notification)
    db.commit()
    assert db.get(Notification, notification.id).incident_id == incident.id


# ---------- audit_log ----------


def make_entry(db, **overrides) -> AuditLogEntry:
    values = {
        "type": AuditEventType.MAINTENANCE_CLOSURE,
        "title": "Închidere de mentenanță",
        "description": "2 rezervări anulate",
        "result": "Blocare aplicată",
        "reference": "INC-1",
        "actor_user_id": ADMIN,
        "facility_id": TEREN,
    }
    entry = AuditLogEntry(**{**values, **overrides})
    db.add(entry)
    db.commit()
    return entry


def test_audit_entry_records_who_and_when(db):
    entry = make_entry(db)
    db.refresh(entry)
    assert entry.occurred_at is not None
    assert entry.actor_user_id == ADMIN
    # acțiune a sistemului: fără autor
    assert make_entry(db, actor_user_id=None).actor_user_id is None


def test_audit_entry_needs_a_title(db):
    rejected(db, lambda: make_entry(db, title="  "))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_log SET title = 'Altceva' WHERE id = :id",
        "DELETE FROM audit_log WHERE id = :id",
    ],
)
def test_audit_log_cannot_be_changed_or_deleted(db, statement):
    entry = make_entry(db)
    with pytest.raises(DBAPIError, match="nu poate fi modificat sau șters"):
        db.execute(text(statement), {"id": entry.id})
    db.rollback()
    assert db.get(AuditLogEntry, entry.id).title == "Închidere de mentenanță"


# ---------- migrarea pentru baze existente ----------


def test_migration_is_safe_to_run_on_an_up_to_date_database():
    """Scriptul pentru baze existente rulează fără erori și peste schema curentă."""
    script = ROOT / "database" / "migrations" / "2026-12-03_admin_tables.sql"
    dsn = TEST_URL.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(dsn, autocommit=True) as conn:
        for _ in range(2):
            conn.execute(script.read_text(encoding="utf-8"))


def test_reopen_migration_relaxes_the_constraint():
    """KAN-58: pe o bază cu vechea regulă (`>`), migrarea o înlocuiește (`>=`)."""
    script = (
        ROOT / "database" / "migrations" / "2026-12-03_incident_reopen_from_start.sql"
    )
    dsn = TEST_URL.replace("postgresql+psycopg://", "postgresql://")
    definition = (
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'ck_incidents_reopen'"
    )
    with psycopg.connect(dsn, autocommit=True) as conn:
        current = conn.execute(definition).fetchone()[0]
        conn.execute("ALTER TABLE incidents DROP CONSTRAINT ck_incidents_reopen")
        conn.execute(
            "ALTER TABLE incidents ADD CONSTRAINT ck_incidents_reopen CHECK ("
            + current.removeprefix("CHECK (").removesuffix(")").replace(">=", ">")
            + ")"
        )
        assert ">=" not in conn.execute(definition).fetchone()[0]
        for _ in range(2):
            conn.execute(script.read_text(encoding="utf-8"))
        assert conn.execute(definition).fetchone()[0] == current
