"""KAN-106: importul orarului universitar din CSV
(`POST /admin/activities/import/preview` și `POST /admin/activities/import`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00. Rândurile folosesc zile viitoare
din ianuarie 2030 (14 ianuarie este tot luni).
"""

from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.models import (
    AuditLogEntry,
    BlockedSlot,
    BlockReason,
    Booking,
    BookingStatus,
    UniversityActivity,
)
from app.services.activity_import_service import ActivityImportService
from tests.conftest import ADMIN, ANDREI, DARIA, SALA, TEREN, headers, make_booking

URL = "/v1/admin/activities/import"
HEADER = (
    "nume;tip;facilitate;organizator;data;ora_inceput;ora_sfarsit;"
    "repetare;pana_la;mesaj_calendar"
)
BASKET = (
    "Curs baschet;curs;Sală de sport;FEFS;2030-01-14;10:00;12:00;saptamanal;2030-02-04;"
)
GALA = "Gala sportului;eveniment;Teren;Liga studenților;15.01.2030;16:00;18:00;;;Gală"


def csv_text(*rows: str, header: str = HEADER) -> bytes:
    return "\n".join([header, *rows]).encode("utf-8")


def send(client, data: bytes, path: str = "/preview", user: int = ADMIN, **params):
    return client.post(
        URL + path,
        content=data,
        params=params,
        headers={**headers(user), "Content-Type": "text/csv"},
    )


def count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


# ---------- previzualizare ----------


def test_preview_checks_rows_without_saving(client, db):
    response = send(client, csv_text(BASKET, GALA))
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["totalRows"], data["okRows"], data["errorRows"]) == (2, 2, 0)
    assert data["canImport"] is True
    basket, gala = data["rows"]
    assert basket["row"] == 2 and basket["status"] == "ok"
    assert basket["facilityId"] == SALA and basket["occurrences"] == 4
    assert basket["startTime"] == "2030-01-14T10:00:00+02:00"
    assert gala["facilityName"] == "Teren" and gala["occurrences"] == 1
    assert count(db, UniversityActivity) == 0
    assert count(db, BlockedSlot) == 0


@pytest.mark.parametrize(
    ("row", "message"),
    [
        ("Cu;curs;Teren;FEFS;2030-01-14;10:00;11:00;;;", "Numele"),
        ("Curs X;seminar;Teren;FEFS;2030-01-14;10:00;11:00;;;", "Tipul"),
        ("Curs X;curs;Patinoar;FEFS;2030-01-14;10:00;11:00;;;", "Patinoar"),
        ("Curs X;curs;Teren;;2030-01-14;10:00;11:00;;;", "Organizatorul"),
        ("Curs X;curs;Teren;FEFS;14/01/2030;10:00;11:00;;;", "Data"),
        ("Curs X;curs;Teren;FEFS;2030-01-14;10;11:00;;;", "Orele"),
        ("Curs X;curs;Teren;FEFS;2030-01-14;10:00;11:00;lunar;;", "Repetarea"),
        ("Curs X;curs;Teren;FEFS;2030-01-14;10:00;11:00;saptamanal;;", "pana_la"),
        # Regulile activităților (aceleași ca la adăugarea manuală):
        ("Curs X;curs;Teren;FEFS;2030-01-14;06:00;07:00;;;", "între"),
        ("Curs X;curs;Teren;FEFS;2030-01-02;10:00;11:00;;;", "început"),
        ("Curs X;curs;Teren;FEFS;2030-01-14;10:30;11:30;;;", "ore fixe"),
        ("Curs X;curs;Teren;FEFS;2030-01-14;10:00;11:00;saptamanal;2030-12-30;", "26"),
    ],
)
def test_preview_reports_row_errors_in_romanian(client, row, message):
    data = send(client, csv_text(row)).json()
    [result] = data["rows"]
    assert result["status"] == "error"
    assert any(message in error for error in result["errors"]), result["errors"]
    assert data["canImport"] is False and data["errorRows"] == 1


def test_comma_separator_ids_short_dates_and_names_without_diacritics(client):
    data = send(
        client,
        csv_text(
            "Curs inot,curs,3,FEFS,21.01.2030,08:00,09:00,o data,,",
            "Curs volei,course,SALA DE SPORT,FEFS,2030-01-21,12:00,13:00,,,",
            header=HEADER.replace(";", ","),
        ),
    ).json()
    assert [r["status"] for r in data["rows"]] == ["ok", "ok"]
    assert [r["facilityName"] for r in data["rows"]] == ["Bazin", "Sală de sport"]


def test_excel_files_in_windows_1250_and_utf8_with_bom_are_read(client):
    # Excel salvează în Windows-1250 cu „ş” (sedilă); UTF-8 acceptă orice literă.
    row = "Antrenament ştafetă;curs;Teren;Educaţie Fizică;2030-01-16;10:00;11:00;;;"
    for data in (
        csv_text(row).decode().encode("cp1250"),
        b"\xef\xbb\xbf" + csv_text(row),
    ):
        [result] = send(client, data).json()["rows"]
        assert result["status"] == "ok"
        assert result["name"] == "Antrenament ştafetă"


def test_header_names_may_have_diacritics_and_spaces(client):
    header = "Nume;Tip;Facilitate;Organizator;Data;Ora început;Ora sfârșit"
    data = send(client, csv_text(GALA.rsplit(";", 3)[0], header=header)).json()
    assert data["rows"][0]["status"] == "ok"


def test_rows_overlapping_each_other_are_errors(client):
    other = "Curs volei;curs;Sală de sport;FEFS;2030-01-28;11:00;12:00;;;"
    data = send(client, csv_text(BASKET, other)).json()
    assert data["rows"][0]["status"] == "ok"
    assert data["rows"][1]["status"] == "error"
    assert "rândul 2" in data["rows"][1]["errors"][0]


def test_overlap_with_maintenance_is_an_error(client, db):
    db.add(
        BlockedSlot(
            facility_id=TEREN,
            created_by_user_id=ADMIN,
            start_time=datetime(2030, 1, 15, 17),
            end_time=datetime(2030, 1, 15, 19),
            reason=BlockReason.MAINTENANCE,
        )
    )
    db.commit()
    [result] = send(client, csv_text(GALA)).json()["rows"]
    assert result["status"] == "error"
    assert "mentenanță" in result["errors"][0]


def test_bookings_in_the_way_are_shown_as_conflicts(client, db):
    make_booking(db, ANDREI, SALA, datetime(2030, 1, 21, 10))
    make_booking(db, DARIA, SALA, datetime(2030, 1, 28, 11))
    data = send(client, csv_text(BASKET, GALA)).json()
    assert data["rows"][0]["status"] == "conflict"
    assert data["rows"][0]["affectedBookings"] == 2
    assert (data["conflictRows"], data["affectedBookings"]) == (1, 2)
    assert data["canImport"] is True


# ---------- erori ale fișierului ----------


def test_missing_columns(client):
    response = send(client, csv_text("x;y", header="nume;tip"))
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_CSV_HEADER"
    assert "facilitate" in response.json()["extensions"]["missingColumns"]


@pytest.mark.parametrize("data", [b"", b"\n\n", csv_text(), csv_text(";;;;;;", "")])
def test_empty_files(client, data):
    response = send(client, data)
    assert response.status_code == 422
    assert response.json()["code"] == "EMPTY_FILE"


def test_file_too_large(client):
    response = send(client, csv_text(GALA) + b"#" * (512 * 1024))
    assert response.status_code == 413
    assert response.json()["code"] == "FILE_TOO_LARGE"


def test_too_many_rows(client):
    response = send(client, csv_text(*[GALA] * 501))
    assert response.status_code == 422
    assert response.json()["code"] == "TOO_MANY_ROWS"


# ---------- import ----------


def test_import_creates_all_activities_with_their_occurrences(client, db):
    response = send(client, csv_text(BASKET, GALA), path="")
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["created"] == 2 and data["cancelledBookings"] == 0
    assert [a["name"] for a in data["activities"]] == ["Curs baschet", "Gala sportului"]
    assert count(db, UniversityActivity) == 2
    assert count(db, BlockedSlot) == 5  # 4 săptămâni de baschet + gala
    entries = db.scalars(select(AuditLogEntry)).all()
    assert len(entries) == 2
    assert all(e.description.endswith("· import CSV") for e in entries)


def test_import_with_an_error_row_imports_nothing(client, db):
    bad = "Curs X;curs;Patinoar;FEFS;2030-01-14;10:00;11:00;;;"
    response = send(client, csv_text(GALA, bad), path="")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "IMPORT_HAS_ERRORS"
    assert body["extensions"]["rows"][0]["row"] == 3
    assert count(db, UniversityActivity) == 0


def test_import_over_bookings_needs_confirmation(client, db):
    booking = make_booking(db, ANDREI, SALA, datetime(2030, 1, 21, 10))
    response = send(client, csv_text(BASKET), path="")
    assert response.status_code == 409
    assert response.json()["code"] == "ACTIVITY_CONFLICTS_WITH_BOOKINGS"
    assert count(db, UniversityActivity) == 0

    response = send(client, csv_text(BASKET), path="", resolveConflicts="true")
    assert response.status_code == 201, response.text
    assert response.json()["cancelledBookings"] == 1
    db.expire_all()
    assert db.get(Booking, booking.id).status == BookingStatus.CANCELLED


def test_importing_the_same_file_twice_is_refused(client):
    assert send(client, csv_text(GALA), path="").status_code == 201
    response = send(client, csv_text(GALA), path="")
    assert response.status_code == 422
    assert "activitate USV" in response.json()["extensions"]["rows"][0]["errors"][0]


# ---------- acces ----------


@pytest.mark.parametrize("path", ["/preview", ""])
def test_only_administrators_can_import(client, path):
    assert send(client, csv_text(GALA), path=path, user=ANDREI).status_code == 403
    response = client.post(
        URL + path, content=csv_text(GALA), headers={"Content-Type": "text/csv"}
    )
    assert response.status_code == 401


def test_swagger_documents_a_csv_body(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in ("/v1/admin/activities/import/preview", "/v1/admin/activities/import"):
        assert "text/csv" in paths[path]["post"]["requestBody"]["content"]


def test_the_example_file_in_the_project_is_valid(db):
    """`database/exemple/orar_exemplu.csv` (cu datele din 2027) se citește fără
    erori de format. Regulile cu „acum” nu se verifică aici: în teste e 2030."""
    path = Path(__file__).resolve().parent.parent / "database/exemple/orar_exemplu.csv"
    rows = ActivityImportService(db)._parse(path.read_bytes())
    assert len(rows) == 4
    assert all(row.body is not None and not row.errors for row in rows)
