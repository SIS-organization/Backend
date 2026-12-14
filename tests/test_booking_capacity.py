"""KAN-14: regula anti-suprapunere din baza de date.

Triggerul `trg_bookings_capacity` (vezi `schema.sql`) refuză o rezervare activă
care ar depăși capacitatea facilității în acel interval, oricine ar scrie în
tabel: aplicația, un script sau pgAdmin. Testele scriu direct în DB (fără
regulile aplicației), apoi verifică și traducerea erorii în 409 la API, și cazul
real pentru care există regula: două tranzacții simultane pe același interval.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
"""

import threading
from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.models import Booking, BookingStatus, Facility
from tests.conftest import (
    ANDREI,
    BAZIN,
    DARIA,
    FITNESS,
    TEREN,
    headers,
    make_booking,
    slot,
)

# INSERT simplu, ca dintr-un script sau din pgAdmin (fără regulile aplicației).
INSERT_SQL = text(
    "INSERT INTO bookings (user_id, facility_id, start_time, end_time) "
    "VALUES (:u, :f, :s, :e)"
)

TEN = datetime(2030, 1, 8, 10)
ELEVEN = datetime(2030, 1, 8, 11)


def insert(
    db, user_id=ANDREI, facility_id=TEREN, start=TEN, end=None, status="confirmed"
):
    """INSERT direct în SQL (ca dintr-un script sau din pgAdmin)."""
    db.execute(
        text(
            "INSERT INTO bookings (user_id, facility_id, start_time, end_time, status) "
            "VALUES (:u, :f, :s, :e, :st)"
        ),
        {
            "u": user_id,
            "f": facility_id,
            "s": start,
            "e": end or start.replace(hour=start.hour + 1),
            "st": status,
        },
    )
    db.commit()


def assert_rejected(exc_info) -> None:
    """Eroarea vine din regula KAN-14: codul 23P01 și constrângerea ei."""
    orig = exc_info.value.orig
    assert orig.sqlstate == "23P01"
    assert orig.diag.constraint_name == "bookings_capacity"


# ---------- regula în baza de date ----------


def test_second_insert_on_the_same_interval_is_rejected(db):
    """Criteriul din Jira: al doilea INSERT pe același interval este respins."""
    insert(db, ANDREI)
    with pytest.raises(IntegrityError) as exc_info:
        insert(db, DARIA)
    assert_rejected(exc_info)
    db.rollback()
    assert db.scalar(text("SELECT count(*) FROM bookings")) == 1


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (datetime(2030, 1, 8, 9), datetime(2030, 1, 8, 11)),  # îl cuprinde
        (
            datetime(2030, 1, 8, 10, 30),
            datetime(2030, 1, 8, 11, 30),
        ),  # se suprapune parțial
        (datetime(2030, 1, 8, 9, 30), datetime(2030, 1, 8, 10, 30)),  # începe înainte
    ],
)
def test_partial_overlaps_are_rejected(db, start, end):
    insert(db, ANDREI)
    with pytest.raises(IntegrityError) as exc_info:
        insert(db, DARIA, start=start, end=end)
    assert_rejected(exc_info)


def test_adjacent_intervals_are_allowed(db):
    insert(db, ANDREI, start=TEN)
    insert(db, DARIA, start=ELEVEN)  # 11:00–12:00 începe exact când se termină primul
    insert(db, DARIA, start=datetime(2030, 1, 8, 9))
    assert db.scalar(text("SELECT count(*) FROM bookings")) == 3


def test_other_facility_at_the_same_time_is_allowed(db):
    insert(db, ANDREI, TEREN)
    insert(db, DARIA, FITNESS)
    assert db.scalar(text("SELECT count(*) FROM bookings")) == 2


def test_capacity_above_one_allows_that_many(db):
    capacity = db.get(Facility, BAZIN).capacity
    assert capacity > 1
    for user in range(capacity):
        insert(db, ANDREI if user % 2 == 0 else DARIA, BAZIN)
    with pytest.raises(IntegrityError) as exc_info:
        insert(db, ANDREI, BAZIN)
    assert_rejected(exc_info)


def test_cancelled_bookings_do_not_count(db):
    insert(db, ANDREI, status="cancelled")
    insert(db, DARIA)  # intervalul e liber: rezervarea lui Andrei e anulată
    insert(db, ANDREI, status="cancelled")  # o anulare nu ocupă nimic
    assert (
        db.scalar(text("SELECT count(*) FROM bookings WHERE status = 'confirmed'")) == 1
    )


def test_reactivating_into_a_full_interval_is_rejected(db):
    cancelled = make_booking(db, ANDREI, status=BookingStatus.CANCELLED)
    make_booking(db, DARIA)
    cancelled.status = BookingStatus.CONFIRMED
    with pytest.raises(IntegrityError) as exc_info:
        db.commit()
    assert_rejected(exc_info)


def test_moving_into_an_occupied_interval_is_rejected(db):
    make_booking(db, ANDREI, start=TEN)
    other = make_booking(db, DARIA, start=ELEVEN)
    other.start_time, other.end_time = TEN, ELEVEN
    with pytest.raises(IntegrityError) as exc_info:
        db.commit()
    assert_rejected(exc_info)


def test_a_booking_does_not_conflict_with_itself(db):
    booking = make_booking(db, ANDREI)
    booking.end_time = datetime(
        2030, 1, 8, 12
    )  # se prelungește peste propriul interval
    db.commit()
    db.refresh(booking)
    assert booking.end_time == datetime(2030, 1, 8, 12)


def test_other_updates_are_not_checked(db):
    """Triggerul pornește doar la facilitate / interval / stare; alte câmpuri
    (ex. reminderul) se pot actualiza oricând."""
    booking = make_booking(db, ANDREI)
    booking.reminder_sent_at = datetime(2030, 1, 8, 8)
    db.commit()


# ---------- traducerea la API ----------


def test_api_returns_409_when_the_database_rejects(client, db, monkeypatch):
    """Dacă verificarea aplicației este ocolită (ca la două cereri simultane),
    baza de date refuză, iar API-ul răspunde la fel ca verificarea aplicației."""
    make_booking(db, ANDREI)
    monkeypatch.setattr(
        "app.repositories.booking_repository.BookingRepository.count_overlapping",
        lambda self, *args, **kwargs: 0,
    )
    response = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, **slot(8, 10)},
        headers=headers(DARIA),
    )
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "SLOT_ALREADY_BOOKED"
    assert body["extensions"] == {"waitlistAvailable": True}
    db.expire_all()
    assert db.query(Booking).count() == 1


# ---------- concurența (motivul regulii) ----------


def test_two_simultaneous_transactions_cannot_both_succeed():
    """Două tranzacții inserează în același timp pe același interval: a doua
    așteaptă blocarea facilității, apoi este refuzată după commit-ul primei."""
    first, second = SessionLocal(), SessionLocal()
    results: dict[str, str] = {}
    try:
        first.execute(
            INSERT_SQL,
            {"u": ANDREI, "f": TEREN, "s": TEN, "e": ELEVEN},
        )  # încă necomis: ține blocată facilitatea

        def insert_second() -> None:
            try:
                second.execute(
                    INSERT_SQL,
                    {"u": DARIA, "f": TEREN, "s": TEN, "e": ELEVEN},
                )
                second.commit()
                results["second"] = "ok"
            except IntegrityError as error:
                second.rollback()
                results["second"] = error.orig.diag.constraint_name

        worker = threading.Thread(target=insert_second)
        worker.start()
        worker.join(timeout=1)
        assert worker.is_alive(), "a doua tranzacție trebuia să aștepte"
        first.commit()
        worker.join(timeout=10)
        assert results == {"second": "bookings_capacity"}
    finally:
        first.close()
        second.close()
