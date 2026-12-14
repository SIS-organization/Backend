"""KAN-59: jurnalul de acțiuni – cine, ce și când, plus `GET /admin/audit-log`."""

import csv
import io
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.main import app
from app.models import AuditEventType, AuditLogEntry, Booking
from app.services.audit_service import AuditService
from tests.conftest import (
    ADMIN,
    ANDREI,
    BAZIN,
    DARIA,
    ELENA,
    TEREN,
    VLAD,
    headers,
    slot,
)

URL = "/v1/admin/audit-log"
# „Acum” în teste (FAKE_NOW din conftest), cu offset-ul din API.
NOW_API = "2030-01-07T09:00:00+02:00"


def book(client, user=ANDREI, facility=TEREN, **slot_args):
    response = client.post(
        "/v1/bookings",
        json={"facilityId": facility, **slot(**slot_args)},
        headers=headers(user),
    )
    assert response.status_code == 201, response.text
    return response.json()


def cancel(client, booking_id, user=ANDREI, reason=None):
    body = {"reason": reason} if reason else None
    response = client.post(
        f"/v1/bookings/{booking_id}/cancel", json=body, headers=headers(user)
    )
    assert response.status_code == 200, response.text
    return response.json()


def audit(client, **params):
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    return response.json()


def add_entry(db, occurred_at, **overrides) -> AuditLogEntry:
    """O intrare scrisă direct în tabel (pentru filtre, ordine și export)."""
    values = {
        "occurred_at": occurred_at,
        "type": AuditEventType.MAINTENANCE_CLOSURE,
        "title": "Închidere de mentenanță",
        "actor_user_id": ADMIN,
        "facility_id": TEREN,
    }
    entry = AuditLogEntry(**{**values, **overrides})
    db.add(entry)
    db.commit()
    return entry


def count_entries(db) -> int:
    return db.scalar(select(func.count()).select_from(AuditLogEntry))


# ---------- acțiunile apar în jurnal, cu autorul și ora ----------


def test_new_booking_is_logged_with_author_and_time(client):
    booking = book(client)
    [entry] = audit(client)["items"]
    assert entry["type"] == "reservation_confirmed"
    assert entry["title"] == "Rezervare confirmată"
    assert entry["occurredAt"] == NOW_API
    assert entry["actor"] == {
        "id": ANDREI,
        "name": "Andrei Munteanu",
        "role": "student",
    }
    assert entry["reference"] == booking["code"]
    assert entry["facilityId"] == TEREN
    assert entry["description"] == "Teren · 08.01.2030, 10:00–11:00"
    assert entry["result"] == "Confirmată"


def test_cancellation_by_the_owner_is_logged(client):
    booking = book(client)
    cancel(client, booking["id"], reason="Nu mai pot ajunge.")
    entry = audit(client, type="booking_cancelled")["items"][0]
    assert entry["actor"]["id"] == ANDREI
    assert entry["result"] == "Anulată de utilizator"
    assert entry["description"].endswith("· Motiv: Nu mai pot ajunge.")
    assert entry["reference"] == booking["code"]


def test_cancellation_by_an_administrator_names_the_administrator(client, db):
    booking = book(client)
    cancel(client, booking["id"], user=ADMIN, reason="Verificare tehnică.")
    entry = audit(client, type="booking_cancelled")["items"][0]
    assert entry["actor"] == {
        "id": ADMIN,
        "name": "Administrator Baza Sportiva",
        "role": "administrator",
    }
    assert entry["result"] == "Anulată de administrator"
    # Contul vizat (titularul rezervării) rămâne legat de intrare.
    stored = db.get(AuditLogEntry, entry["id"])
    assert stored.target_user_id == ANDREI


def test_a_failed_action_leaves_no_entry(client, db):
    book(client)
    # aceeași persoană, același interval: 409, deci nimic nou în jurnal
    again = client.post(
        "/v1/bookings", json={"facilityId": TEREN, **slot()}, headers=headers(ANDREI)
    )
    assert again.status_code == 409
    # rezervare în trecut: 422
    past = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, **slot(day=6)},
        headers=headers(ANDREI),
    )
    assert past.status_code == 422
    assert count_entries(db) == 1


def test_if_the_log_cannot_be_written_the_action_is_not_saved(db, monkeypatch):
    """Jurnalul și acțiunea sunt în aceeași tranzacție: nu rămâne o acțiune
    nejurnalizată."""

    def broken(*args, **kwargs):
        raise RuntimeError("jurnal indisponibil")

    monkeypatch.setattr(AuditService, "booking_confirmed", broken)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(
            "/v1/bookings",
            json={"facilityId": TEREN, **slot()},
            headers=headers(ANDREI),
        )
    assert response.status_code == 500
    assert db.scalar(select(func.count()).select_from(Booking)) == 0
    assert count_entries(db) == 0


def test_waitlist_offer_and_accept_are_logged(client):
    """Oferta (trimisă de sistem) și rezervarea din listă apar în jurnal."""
    first = book(client, user=ANDREI)
    joined = client.post(
        "/v1/waitlist",
        json={"facilityId": TEREN, **slot()},
        headers=headers(DARIA),
    )
    assert joined.status_code == 201, joined.text
    cancel(client, first["id"])

    offer = audit(client, type="notification_sent")["items"][0]
    assert offer["actor"] is None  # sistemul
    assert offer["result"] == "Trimisă"
    assert offer["facilityId"] == TEREN

    accepted = client.post(
        f"/v1/waitlist/{joined.json()['id']}/accept", headers=headers(DARIA)
    )
    assert accepted.status_code == 200, accepted.text
    confirmations = audit(client, type="reservation_confirmed", actorId=DARIA)
    [entry] = confirmations["items"]
    assert entry["description"].endswith("· din lista de așteptare")
    assert entry["reference"] == accepted.json()["code"]


# ---------- GET /admin/audit-log: ordine, paginare, filtre ----------


def test_newest_first_and_paginated(client, db):
    for hour in (8, 9, 10):
        add_entry(db, datetime(2030, 1, 7, hour), reference=f"INC-{hour}")
    page1 = audit(client, pageSize=2)
    assert [e["reference"] for e in page1["items"]] == ["INC-10", "INC-9"]
    assert (page1["page"], page1["pageSize"], page1["totalItems"]) == (1, 2, 3)
    assert page1["totalPages"] == 2
    page2 = audit(client, pageSize=2, page=2)
    assert [e["reference"] for e in page2["items"]] == ["INC-8"]


def test_empty_log(client):
    body = audit(client)
    assert body["items"] == []
    assert (body["totalItems"], body["totalPages"]) == (0, 0)


def test_filters(client, db):
    add_entry(db, datetime(2030, 1, 7, 23, 59), reference="A")
    add_entry(db, datetime(2030, 1, 8, 0, 0), reference="B", facility_id=BAZIN)
    add_entry(
        db,
        datetime(2030, 1, 8, 12),
        reference="C",
        type=AuditEventType.USER_ACCESS_CHANGED,
        title="Acces modificat",
        actor_user_id=None,
        facility_id=None,
    )

    def refs(**params):
        return sorted(e["reference"] for e in audit(client, **params)["items"])

    # ziua în ora locală: 23:59 aparține zilei de 7, 00:00 zilei de 8
    assert refs(date="2030-01-07") == ["A"]
    assert refs(date="2030-01-08") == ["B", "C"]
    assert refs(type="user_access_changed") == ["C"]
    assert refs(facilityId=BAZIN) == ["B"]
    assert refs(actorId=ADMIN) == ["A", "B"]
    assert refs(actorId=ANDREI) == []
    assert refs(date="2030-01-08", facilityId=BAZIN) == ["B"]


@pytest.mark.parametrize(
    "params",
    [
        {"type": "necunoscut"},
        {"date": "azi"},
        {"pageSize": 101},
        {"page": 0},
        {"actorId": 0},
        {"facilityId": "abc"},
    ],
)
def test_invalid_query_is_400(client, params):
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


# ---------- doar administratorii ----------


def admin_operations() -> list[tuple[str, str]]:
    return [
        (method.upper(), path)
        for path, ops in app.openapi()["paths"].items()
        if path.startswith("/v1/admin")
        for method in ops
    ]


def test_audit_endpoints_are_documented_under_admin():
    assert ("GET", URL) in admin_operations()
    assert ("GET", f"{URL}/export") in admin_operations()


@pytest.mark.parametrize(("method", "path"), admin_operations())
@pytest.mark.parametrize("user_id", [ANDREI, ELENA, VLAD])
def test_every_admin_endpoint_is_forbidden_for_other_roles(
    client, method, path, user_id
):
    response = client.request(method, path, headers=headers(user_id))
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_the_log_is_not_readable_through_other_routes(client):
    """Un student nu vede jurnalul nici măcar filtrat pe propriile acțiuni."""
    response = client.get(URL, params={"actorId": ANDREI}, headers=headers(ANDREI))
    assert response.status_code == 403


# ---------- export CSV ----------


def read_csv(response) -> list[list[str]]:
    text = response.content.decode("utf-8")
    assert text.startswith("﻿")  # BOM, ca Excel să citească diacriticele
    return list(csv.reader(io.StringIO(text[1:]), delimiter=";"))


def test_export_csv(client, db):
    add_entry(
        db, datetime(2030, 1, 8, 10), reference="INC-1", result="Blocare aplicată"
    )
    add_entry(
        db,
        datetime(2030, 1, 7, 10),
        type=AuditEventType.NOTIFICATION_SENT,
        title="Notificare",
        actor_user_id=None,
    )
    response = client.get(
        f"{URL}/export", params={"date": "2030-01-08"}, headers=headers(ADMIN)
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == (
        'attachment; filename="jurnal-actiuni-2030-01-08.csv"'
    )
    assert response.headers["cache-control"] == "no-store"
    header, *rows = read_csv(response)
    assert header[:3] == ["Data și ora", "Tip", "Acțiune"]
    assert rows == [
        [
            "2030-01-08T10:00:00+02:00",
            "Închidere de mentenanță",
            "Închidere de mentenanță",
            "",
            "Blocare aplicată",
            "INC-1",
            "Administrator Baza Sportiva",
            "administrator",
            str(TEREN),
        ]
    ]


def test_export_without_date_has_everything_and_names_the_system(client, db):
    add_entry(
        db,
        datetime(2030, 1, 7, 10),
        type=AuditEventType.NOTIFICATION_SENT,
        title="Notificare",
        actor_user_id=None,
        facility_id=None,
    )
    response = client.get(f"{URL}/export", headers=headers(ADMIN))
    assert 'filename="jurnal-actiuni.csv"' in response.headers["content-disposition"]
    [_, row] = read_csv(response)
    assert row[6:] == ["Sistem", "", ""]


def test_export_cannot_inject_formulas_into_excel(client, db):
    add_entry(
        db,
        datetime(2030, 1, 7, 10),
        title='=HYPERLINK("http://rau.example")',
        description="+1+1",
        result="-2",
        reference="@SUM(A1)",
    )
    [_, row] = read_csv(client.get(f"{URL}/export", headers=headers(ADMIN)))
    assert row[2:6] == [
        '\'=HYPERLINK("http://rau.example")',
        "'+1+1",
        "'-2",
        "'@SUM(A1)",
    ]


def test_export_only_csv_for_now(client):
    response = client.get(
        f"{URL}/export", params={"format": "xlsx"}, headers=headers(ADMIN)
    )
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"
