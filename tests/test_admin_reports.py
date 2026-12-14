"""KAN-83: raportul de activitate (`/admin/reports/summary`, `/admin/reports/export`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
Perioada folosită: ianuarie 2030.
"""

from datetime import datetime
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.models import BookingStatus, Facility, Incident, IncidentType
from tests.conftest import (
    ADMIN,
    ANDREI,
    BAZIN,
    DARIA,
    ELENA,
    FITNESS,
    SALA,
    TEREN,
    VLAD,
    headers,
    make_booking,
)

URL = "/v1/admin/reports"
JANUARY = {"from": "2030-01-01", "to": "2030-01-31"}


def summary(client, **params) -> dict:
    response = client.get(
        f"{URL}/summary", params={**JANUARY, **params}, headers=headers(ADMIN)
    )
    assert response.status_code == 200, response.text
    return response.json()


def rows(data: dict) -> dict[int, tuple[int, int, int, int]]:
    """facilityId → (viitoare, finalizate, anulate, total)."""
    return {
        r["facilityId"]: (r["upcoming"], r["completed"], r["cancelled"], r["total"])
        for r in data["byFacility"]
    }


def january_bookings(db) -> None:
    """Rezervările din exemplul de bază (și două în afara lui ianuarie)."""
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))  # viitoare
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 7, 9))  # în desfășurare
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 7, 8))  # încheiată
    make_booking(db, ANDREI, BAZIN, datetime(2030, 1, 3, 10))  # încheiată
    make_booking(
        db, DARIA, BAZIN, datetime(2030, 1, 5, 10), status=BookingStatus.CANCELLED
    )
    make_booking(
        db, ELENA, SALA, datetime(2030, 1, 5, 12), status=BookingStatus.COMPLETED
    )
    make_booking(db, ANDREI, TEREN, datetime(2029, 12, 31, 20))  # decembrie
    make_booking(db, ANDREI, TEREN, datetime(2030, 2, 1, 8))  # februarie


def add_closure(db, facility: int, start: datetime, affected=2, refunded=1, notified=2):
    db.add(
        Incident(
            facility_id=facility,
            type=IncidentType.REPAIR,
            public_reason="Reparație la instalație",
            start_time=start,
            end_time=start.replace(hour=start.hour + 2),
            affected_bookings=affected,
            quotas_refunded=refunded,
            notified_users=notified,
            created_by_user_id=ADMIN,
        )
    )
    db.commit()


# ---------- raportul ----------


def test_empty_period(client):
    data = summary(client)
    assert data["period"] == {"from": "2030-01-01", "to": "2030-01-31"}
    assert data["totals"] == {
        "registered": 0,
        "upcomingConfirmed": 0,
        "completed": 0,
        "cancelled": 0,
    }
    assert [r["facilityId"] for r in data["byFacility"]] == [
        TEREN,
        FITNESS,
        BAZIN,
        SALA,
    ]
    assert data["byFacility"][0]["facilityName"] == "Teren"
    assert data["maintenance"] == {
        "closures": 0,
        "bookingsCancelled": 0,
        "quotasRefunded": 0,
        "usersNotified": 0,
    }
    assert data["note"] == "Date agregate, fără informații personale."


def test_counts_by_status_and_facility(client, db):
    january_bookings(db)
    data = summary(client)
    assert data["totals"] == {
        "registered": 6,
        "upcomingConfirmed": 2,
        "completed": 3,
        "cancelled": 1,
    }
    assert rows(data) == {
        TEREN: (2, 1, 0, 3),
        FITNESS: (0, 0, 0, 0),
        BAZIN: (0, 1, 1, 2),
        SALA: (0, 1, 0, 1),
    }


def test_period_edges_are_inclusive(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 10, 8))
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 12, 20))
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 13, 8))  # a doua zi după
    data = summary(client, **{"from": "2030-01-10", "to": "2030-01-12"})
    assert data["totals"]["registered"] == 2


def test_single_day(client, db):
    january_bookings(db)
    data = summary(client, **{"from": "2030-01-07", "to": "2030-01-07"})
    assert rows(data)[TEREN] == (1, 1, 0, 2)


def test_facility_filter(client, db):
    january_bookings(db)
    add_closure(db, TEREN, datetime(2030, 1, 9, 10))
    add_closure(db, BAZIN, datetime(2030, 1, 9, 10), affected=5)
    data = summary(client, facilityId=BAZIN)
    assert rows(data) == {BAZIN: (0, 1, 1, 2)}
    assert data["totals"]["registered"] == 2
    assert data["maintenance"]["closures"] == 1
    assert data["maintenance"]["bookingsCancelled"] == 5


def test_maintenance_in_period(client, db):
    add_closure(db, TEREN, datetime(2030, 1, 9, 10), affected=2, refunded=1)
    add_closure(db, SALA, datetime(2030, 1, 20, 14), affected=1, refunded=1)
    add_closure(db, TEREN, datetime(2030, 2, 3, 10), affected=9)  # februarie
    assert summary(client)["maintenance"] == {
        "closures": 2,
        "bookingsCancelled": 3,
        "quotasRefunded": 2,
        "usersNotified": 4,
    }


def test_deactivated_facility_only_with_bookings(client, db):
    db.get(Facility, FITNESS).is_active = False
    db.commit()
    assert FITNESS not in rows(summary(client))
    make_booking(db, ANDREI, FITNESS, datetime(2030, 1, 4, 10))
    assert rows(summary(client))[FITNESS] == (0, 1, 0, 1)
    # cerută anume, apare oricum
    assert FITNESS in rows(
        summary(
            client, **{"from": "2030-03-01", "to": "2030-03-01"}, facilityId=FITNESS
        )
    )


def test_report_has_no_personal_data(client, db):
    january_bookings(db)
    response = client.get(f"{URL}/summary", params=JANUARY, headers=headers(ADMIN))
    for word in ("Andrei", "Munteanu", "Daria", "Elena", "@", "userId"):
        assert word not in response.text


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2030-01-01"},
        {"to": "2030-01-31"},
        {"from": "2030-01-31", "to": "2030-01-01"},
        {"from": "2030-01-01", "to": "2031-01-02"},  # 367 de zile
        {"from": "01.01.2030", "to": "2030-01-31"},
        {**JANUARY, "facilityId": "0"},
        {**JANUARY, "facilityId": "abc"},
        {**JANUARY, "facilityId": "99999999999"},
    ],
)
def test_invalid_query_is_400(client, params):
    response = client.get(f"{URL}/summary", params=params, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_a_full_year_is_allowed(client):
    data = summary(client, **{"from": "2028-01-01", "to": "2028-12-31"})  # 366 zile
    assert data["period"] == {"from": "2028-01-01", "to": "2028-12-31"}


def test_unknown_facility_is_404(client):
    response = client.get(
        f"{URL}/summary", params={**JANUARY, "facilityId": 999}, headers=headers(ADMIN)
    )
    assert response.status_code == 404


# ---------- exportul ----------


def export(client, **params):
    return client.get(
        f"{URL}/export",
        params={**JANUARY, "format": "csv", **params},
        headers=headers(ADMIN),
    )


def test_export_csv(client, db):
    january_bookings(db)
    add_closure(db, TEREN, datetime(2030, 1, 9, 10))
    response = export(client)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert (
        'filename="raport-activitate-2030-01-01-2030-01-31.csv"'
        in response.headers["content-disposition"]
    )
    assert response.content.startswith("﻿".encode())
    lines = response.content.decode("utf-8-sig").split("\r\n")
    assert lines[0] == "Raport de activitate;01.01.2030 – 31.01.2030"
    assert "Facilitate;Viitoare;Finalizate;Anulate;Total" in lines
    assert "Teren;2;1;0;3" in lines
    assert "Bazin;0;1;1;2" in lines
    assert "Total;2;3;1;6" in lines
    header = lines.index(
        "Închideri de mentenanță;Rezervări anulate;Cote restituite;Utilizatori anunțați"
    )
    assert lines[header + 1] == "1;2;1;2"
    assert "Date agregate, fără informații personale." in lines
    assert "Andrei" not in response.content.decode("utf-8-sig")


def test_export_with_facility_filter(client, db):
    january_bookings(db)
    lines = export(client, facilityId=SALA).content.decode("utf-8-sig").split("\r\n")
    assert "Sală de sport;0;1;0;1" in lines
    assert not any(line.startswith("Teren;") for line in lines)


def test_export_is_formula_safe(client, db):
    db.get(Facility, TEREN).name = '=HYPERLINK("http://rau.ro")'
    db.commit()
    text = export(client).content.decode("utf-8-sig")
    # celula primește „'” în față (și ghilimele CSV, pentru că are ghilimele)
    assert "\r\n\"'=HYPERLINK" in text
    assert "\r\n=HYPERLINK" not in text


def test_export_xlsx(client, db):
    january_bookings(db)
    add_closure(db, TEREN, datetime(2030, 1, 9, 10))
    response = export(client, format="xlsx")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["cache-control"] == "no-store"
    assert (
        'filename="raport-activitate-2030-01-01-2030-01-31.xlsx"'
        in response.headers["content-disposition"]
    )
    sheet = load_workbook(BytesIO(response.content)).active
    rows = [list(r) for r in sheet.iter_rows(values_only=True)]
    assert rows[0][0] == "Raport de activitate"
    assert rows[1][:2] == ["Perioada", "01.01.2030 – 31.01.2030"]
    assert rows[2][:2] == ["Facilitate", "Toate facilitățile"]
    assert ["Teren", 2, 1, 0, 3] in rows  # numere reale, nu text
    assert ["Total", 2, 3, 1, 6] in rows
    assert [1, 2, 1, 2, None] in rows
    assert "Andrei" not in str(rows)


def test_export_xlsx_is_formula_safe(client, db):
    db.get(Facility, TEREN).name = '=HYPERLINK("http://rau.ro")'
    db.commit()
    sheet = load_workbook(BytesIO(export(client, format="xlsx").content)).active
    names = [row[0] for row in sheet.iter_rows(values_only=True)]
    assert '\'=HYPERLINK("http://rau.ro")' in names
    assert all(cell.data_type != "f" for row in sheet.iter_rows() for cell in row)


def test_export_pdf(client, db):
    january_bookings(db)
    response = export(client, format="pdf", facilityId=BAZIN)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert (
        'filename="raport-activitate-2030-01-01-2030-01-31.pdf"'
        in response.headers["content-disposition"]
    )
    assert response.content.startswith(b"%PDF-")
    assert response.content.rstrip().endswith(b"%%EOF")


@pytest.mark.parametrize("fmt", ["docx", "PDF", ""])
def test_export_unknown_format_is_400(client, fmt):
    response = export(client, format=fmt)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_export_requires_format(client):
    response = client.get(f"{URL}/export", params=JANUARY, headers=headers(ADMIN))
    assert response.status_code == 400


def test_export_validates_the_period(client):
    response = export(client, **{"from": "2030-02-01", "to": "2030-01-01"})
    assert response.status_code == 400


# ---------- acces ----------

ADMIN_ENDPOINTS = [
    f"{URL}/summary?from=2030-01-01&to=2030-01-31",
    f"{URL}/export?from=2030-01-01&to=2030-01-31&format=csv",
]


@pytest.mark.parametrize("path", ADMIN_ENDPOINTS)
@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins(client, path, user):
    assert client.get(path, headers=headers(user)).status_code == 403


@pytest.mark.parametrize("path", ADMIN_ENDPOINTS)
def test_requires_authentication(client, path):
    assert client.get(path).status_code == 401
