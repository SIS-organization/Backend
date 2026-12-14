"""KAN-81: directorul de utilizatori (`/admin/users`) și suspendarea accesului.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
Seed: Andrei, Daria (studenți), Elena (cadru didactic), Administrator, Vlad (extern).
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.models import (
    AccessStatus,
    AuditEventType,
    AuditLogEntry,
    BookingStatus,
    Notification,
    NotificationCategory,
    User,
    WaitlistEntry,
    WaitlistStatus,
)
from app.services import audit_service
from tests.conftest import (
    ADMIN,
    ANDREI,
    DARIA,
    ELENA,
    FAKE_NOW,
    SALA,
    TEREN,
    VLAD,
    headers,
    make_booking,
)
from tests.test_sso import ANDREI_EMAIL, sign_in

URL = "/v1/admin/users"


def listing(client, **params) -> dict:
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    return response.json()


def ids(data: dict) -> list[int]:
    return [item["id"] for item in data["items"]]


REASON = "Comportament abuziv repetat"


def patch(client, user_id: int, status="suspended", reason=REASON, user=ADMIN):
    return client.patch(
        f"{URL}/{user_id}/access",
        json={"status": status, "reason": reason},
        headers=headers(user),
    )


def set_status(db, user_id: int, status: AccessStatus) -> None:
    db.get(User, user_id).access_status = status
    db.commit()


# ---------- directorul ----------


def test_directory_lists_everyone_by_name(client):
    data = listing(client)
    # Ordinea prenumelui: Administrator, Andrei, Daria, Elena, Vlad.
    assert ids(data) == [ADMIN, ANDREI, DARIA, ELENA, VLAD]
    assert data["totals"] == {"total": 5, "students": 2, "professors": 1, "external": 1}
    assert (data["page"], data["pageSize"], data["totalItems"], data["totalPages"]) == (
        1,
        20,
        5,
        1,
    )


def test_student_row_has_quota(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    make_booking(db, ANDREI, SALA, datetime(2030, 1, 9, 10))
    make_booking(db, ANDREI, SALA, datetime(2030, 1, 10, 10), BookingStatus.CANCELLED)
    make_booking(db, ANDREI, SALA, datetime(2030, 2, 3, 10))  # altă lună
    row = next(r for r in listing(client)["items"] if r["id"] == ANDREI)
    assert row == {
        "id": ANDREI,
        "name": "Andrei Munteanu",
        "email": "andrei.munteanu@student.usv.ro",
        "role": "student",
        "verification": "SSO USV · activ",
        "quotaLabel": "2 / 4 utilizate",
        "quota": {
            "month": "2030-01",
            "included": 4,
            "used": 2,
            "remaining": 2,
            "resetsOn": "2030-02-01",
            "priority": False,
            "limitReached": False,
            "nextPriceTier": "reduced",
            "appliesTo": "student",
        },
    }


def test_labels_for_other_roles_and_statuses(client, db):
    set_status(db, DARIA, AccessStatus.SUSPENDED)
    set_status(db, VLAD, AccessStatus.UNVERIFIED)
    rows = {r["id"]: r for r in listing(client)["items"]}
    # Cadrele didactice au și ele 4 rezervări la preț redus; externii plătesc
    # mereu prețul întreg.
    assert rows[ELENA]["quotaLabel"] == "0 / 4 utilizate"
    assert rows[ELENA]["quota"]["appliesTo"] == "professor"
    assert rows[VLAD]["quotaLabel"] == "Preț întreg"
    assert rows[VLAD]["verification"] == "E-mail · neconfirmat"
    assert rows[DARIA]["verification"] == "SSO USV · suspendat"
    assert rows[ADMIN]["quotaLabel"] == "Nu se aplică"
    assert rows[ADMIN]["quota"] is None


def test_external_active_is_verified(client):
    row = next(r for r in listing(client)["items"] if r["id"] == VLAD)
    assert row["verification"] == "E-mail · verificat"


@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("andrei", [ANDREI]),
        ("MUNTEANU", [ANDREI]),
        ("admin@", [ADMIN]),  # e-mail
        ("rusu@usm.ro", [ELENA]),
        ("@usm.ro", [ADMIN, ELENA]),  # cadrele didactice și administratorul
        ("example.com", [VLAD]),
        ("  daria  ", [DARIA]),
        ("%", []),
        ("_", []),
    ],
)
def test_search_by_name_or_email(client, q, expected):
    assert ids(listing(client, q=q)) == expected


def test_search_ignores_diacritics(client, db):
    user = db.get(User, ELENA)
    user.first_name = "Ștefania"
    db.commit()
    try:
        assert ids(listing(client, q="stefania")) == [ELENA]
    finally:
        user.first_name = "Elena"
        db.commit()


def test_filters_by_role_and_access(client, db):
    set_status(db, DARIA, AccessStatus.SUSPENDED)
    assert ids(listing(client, role="student")) == [ANDREI, DARIA]
    assert ids(listing(client, accessStatus="suspended")) == [DARIA]
    assert ids(listing(client, role="student", accessStatus="active")) == [ANDREI]
    data = listing(client, role="professor")
    assert ids(data) == [ELENA]
    assert data["totals"]["total"] == 5  # totalurile nu depind de filtre


def test_pagination(client):
    data = listing(client, page=2, pageSize=2)
    assert ids(data) == [DARIA, ELENA]
    assert (data["totalItems"], data["totalPages"]) == (5, 3)


@pytest.mark.parametrize(
    "params",
    [
        {"role": "admin"},
        {"accessStatus": "blocked"},
        {"q": "x" * 101},
        {"page": 0},
        {"pageSize": 101},
    ],
)
def test_invalid_query_is_400(client, params):
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


# ---------- exportul ----------


def test_export_csv(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    db.get(User, ELENA).last_login_at = datetime(2030, 1, 6, 18, 30)
    db.commit()
    response = client.get(f"{URL}/export", headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="utilizatori-2030-01-07.csv"'
    )
    text_ = response.content.decode("utf-8")
    assert text_.startswith("﻿")
    lines = text_.lstrip("﻿").strip().split("\r\n")
    assert lines[0] == (
        "Nume;E-mail;Categorie;Verificare / acces;Cotă lunară;Ultima autentificare"
    )
    assert len(lines) == 6
    assert lines[2] == (
        "Andrei Munteanu;andrei.munteanu@student.usv.ro;Student;SSO USV · activ;"
        "1 / 4 utilizate;"
    )
    assert lines[4].endswith(";0 / 4 utilizate;2030-01-06T18:30+02:00")


def test_export_is_formula_safe(client, db):
    user = db.get(User, VLAD)
    user.first_name = "=HYPERLINK(1)"
    db.commit()
    try:
        response = client.get(f"{URL}/export", headers=headers(ADMIN))
        assert "\r\n'=HYPERLINK(1) Ciobanu;" in response.content.decode("utf-8")
    finally:
        user.first_name = "Vlad"
        db.commit()


def test_export_xlsx_is_400(client):
    response = client.get(
        f"{URL}/export", params={"format": "xlsx"}, headers=headers(ADMIN)
    )
    assert response.status_code == 400


# ---------- profilul ----------


def test_profile(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    db.get(User, ANDREI).last_login_at = datetime(2030, 1, 7, 8, 15)
    db.commit()
    response = client.get(f"{URL}/{ANDREI}", headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["id"] == ANDREI
    assert data["name"] == "Andrei Munteanu"
    assert data["email"] == "andrei.munteanu@student.usv.ro"
    assert data["role"] == "student"
    assert data["identitySource"] == "sso"
    assert data["priority"] is True
    assert data["accessStatus"] == "active"
    assert data["quota"]["used"] == 1
    assert data["lastLoginAt"] == "2030-01-07T08:15:00+02:00"
    for field in ("mobileNumber", "faculty", "department", "campus"):
        assert data[field] is None  # nu inventăm date personale
    assert "passwordHash" not in data and "password_hash" not in data


def test_profile_without_login_and_external(client):
    data = client.get(f"{URL}/{VLAD}", headers=headers(ADMIN)).json()
    assert data["lastLoginAt"] is None
    assert data["identitySource"] == "external_email"
    assert data["priority"] is False


def test_profile_view_is_logged_once_per_10_minutes(client, db, monkeypatch):
    client.get(f"{URL}/{ANDREI}", headers=headers(ADMIN))
    client.get(f"{URL}/{ANDREI}", headers=headers(ADMIN))  # reîncărcare
    client.get(f"{URL}/{DARIA}", headers=headers(ADMIN))  # alt profil
    entries = list(
        db.scalars(
            select(AuditLogEntry)
            .where(AuditLogEntry.type == AuditEventType.USER_PROFILE_VIEWED)
            .order_by(AuditLogEntry.id)
        )
    )
    assert [e.target_user_id for e in entries] == [ANDREI, DARIA]
    first = entries[0]
    assert first.actor_user_id == ADMIN
    assert first.title == "Profil consultat"
    assert first.description == "Andrei Munteanu"
    assert first.reference == f"U-{ANDREI}"

    later = FAKE_NOW + timedelta(minutes=11)
    monkeypatch.setattr("app.services.admin_user_service.now_local", lambda: later)
    monkeypatch.setattr("app.services.audit_service.now_local", lambda: later)
    client.get(f"{URL}/{ANDREI}", headers=headers(ADMIN))
    count = db.scalar(
        select(text("count(*)"))
        .select_from(AuditLogEntry)
        .where(AuditLogEntry.type == AuditEventType.USER_PROFILE_VIEWED)
    )
    assert count == 3


def test_unknown_user_is_404(client):
    assert client.get(f"{URL}/999", headers=headers(ADMIN)).status_code == 404
    assert client.get(f"{URL}/999/bookings", headers=headers(ADMIN)).status_code == 404


# ---------- rezervările utilizatorului ----------


def test_user_bookings_most_recent_first(client, db):
    old = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 3, 10))
    soon = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    later = make_booking(db, ANDREI, SALA, datetime(2030, 1, 9, 10))
    make_booking(db, DARIA, TEREN, datetime(2030, 1, 8, 11))
    response = client.get(f"{URL}/{ANDREI}/bookings", headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    data = response.json()
    assert [b["id"] for b in data["items"]] == [later.id, soon.id, old.id]
    assert data["items"][2]["status"] == "completed"  # încheiată
    assert data["totalItems"] == 3
    page = client.get(
        f"{URL}/{ANDREI}/bookings",
        params={"page": 2, "pageSize": 2},
        headers=headers(ADMIN),
    ).json()
    assert [b["id"] for b in page["items"]] == [old.id]
    assert page["totalPages"] == 2


# ---------- suspendarea și reactivarea ----------


def test_suspend(client, db):
    response = patch(client, ANDREI, reason="  Comportament abuziv repetat  ")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["id"] == ANDREI
    assert data["accessStatus"] == "suspended"
    assert data["role"] == "student"  # rolul nu se schimbă
    db.expire_all()
    assert db.get(User, ANDREI).access_status == AccessStatus.SUSPENDED
    entry = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.USER_ACCESS_CHANGED
        )
    ).one()
    assert entry.actor_user_id == ADMIN
    assert entry.target_user_id == ANDREI
    assert entry.title == "Acces suspendat"
    assert entry.description == "Andrei Munteanu · Motiv: Comportament abuziv repetat"
    assert entry.result == "Suspendat"
    assert entry.reference == f"U-{ANDREI}"


def test_reactivate(client, db):
    set_status(db, ANDREI, AccessStatus.SUSPENDED)
    response = patch(client, ANDREI, status="active", reason="Situație clarificată")
    assert response.status_code == 200, response.text
    assert response.json()["accessStatus"] == "active"
    entry = db.scalars(select(AuditLogEntry)).one()
    assert (entry.title, entry.result) == ("Acces reactivat", "Activ")
    # Contul poate folosi din nou aplicația.
    assert client.get("/v1/users/me", headers=headers(ANDREI)).status_code == 200


def test_access_change_appears_in_audit_api(client):
    patch(client, ANDREI)
    response = client.get(
        "/v1/admin/audit-log",
        params={"type": "user_access_changed"},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["title"] == "Acces suspendat"
    assert item["actor"]["id"] == ADMIN


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("suspended", "Accesul este deja suspendat."),
        ("active", "Accesul este deja activ."),
    ],
)
def test_same_status_is_409(client, db, status, expected):
    if status == "suspended":
        set_status(db, ANDREI, AccessStatus.SUSPENDED)
    response = patch(client, ANDREI, status=status)
    assert response.status_code == 409
    assert response.json()["code"] == "ACCESS_UNCHANGED"
    assert response.json()["detail"] == expected


def test_unverified_account_cannot_be_changed(client, db):
    set_status(db, VLAD, AccessStatus.UNVERIFIED)
    for status in ("active", "suspended"):
        response = patch(client, VLAD, status=status)
        assert response.status_code == 409
        assert response.json()["code"] == "ACCOUNT_UNVERIFIED"
    db.expire_all()
    assert db.get(User, VLAD).access_status == AccessStatus.UNVERIFIED


def test_admin_accounts_are_protected(client, db):
    response = patch(client, ADMIN)  # inclusiv propriul cont
    assert response.status_code == 409
    assert response.json()["code"] == "ADMIN_ACCESS_PROTECTED"
    db.expire_all()
    assert db.get(User, ADMIN).access_status == AccessStatus.ACTIVE


@pytest.mark.parametrize(
    "body",
    [
        {"status": "suspended", "reason": "ok"},
        {"status": "suspended", "reason": "   ab   "},
        {"status": "suspended", "reason": "x" * 301},
        {"status": "suspended"},
        {"reason": "Motiv valid"},
        {"status": "unverified", "reason": "Motiv valid"},
        {"status": "blocked", "reason": "Motiv valid"},
    ],
)
def test_invalid_body_is_400(client, db, body):
    response = client.patch(f"{URL}/{ANDREI}/access", json=body, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"
    db.expire_all()
    assert db.get(User, ANDREI).access_status == AccessStatus.ACTIVE


def test_unknown_user_patch_is_404(client):
    assert patch(client, 999).status_code == 404


def test_failure_rolls_back(client, db, monkeypatch):
    def failing(self, *args, **kwargs):
        raise RuntimeError("jurnal indisponibil")

    monkeypatch.setattr(audit_service.AuditService, "record", failing)
    # Eroarea neprevăzută devine 500 INTERNAL_ERROR (KAN-92).
    assert patch(client, ANDREI).status_code == 500
    db.rollback()
    db.expire_all()
    assert db.get(User, ANDREI).access_status == AccessStatus.ACTIVE


# ---------- efectul suspendării ----------

ENDPOINTS = [
    ("GET", "/v1/users/me"),
    ("GET", "/v1/bookings"),
    ("POST", "/v1/bookings"),
    ("GET", "/v1/facilities"),
    ("GET", "/v1/waitlist"),
]


@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
def test_suspended_account_gets_403_everywhere(client, db, method, path):
    patch(client, ANDREI)
    response = client.request(method, path, json={}, headers=headers(ANDREI))
    assert response.status_code == 403
    assert response.json()["code"] == "ACCOUNT_SUSPENDED"


def test_token_issued_before_suspension_stops_working(client):
    token_headers = headers(ANDREI)
    assert client.get("/v1/users/me", headers=token_headers).status_code == 200
    patch(client, ANDREI)
    response = client.get("/v1/users/me", headers=token_headers)
    assert response.status_code == 403


def test_suspended_account_cannot_log_in(client, db):
    set_status(db, ANDREI, AccessStatus.SUSPENDED)
    response = sign_in(client, ANDREI_EMAIL)
    assert response.status_code == 403
    assert response.json()["code"] == "ACCOUNT_SUSPENDED"


def test_login_records_last_login(client, db):
    response = sign_in(client, ANDREI_EMAIL)
    assert response.status_code == 200, response.text
    db.expire_all()
    assert db.get(User, ANDREI).last_login_at is not None


def test_suspension_keeps_bookings(client, db):
    booking = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    patch(client, ANDREI)
    db.expire_all()
    assert db.get(type(booking), booking.id).status == BookingStatus.CONFIRMED


def test_suspended_user_is_skipped_on_waitlist(client, db):
    """Locul eliberat merge la următorul activ din listă, nu la contul suspendat."""
    booking = make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 10))
    first = WaitlistEntry(
        user_id=ANDREI,
        facility_id=TEREN,
        start_time=datetime(2030, 1, 8, 10),
        end_time=datetime(2030, 1, 8, 11),
    )
    second = WaitlistEntry(
        user_id=DARIA,
        facility_id=TEREN,
        start_time=datetime(2030, 1, 8, 10),
        end_time=datetime(2030, 1, 8, 11),
    )
    db.add_all([first, second])
    db.commit()
    patch(client, ANDREI)
    response = client.post(
        f"/v1/admin/bookings/{booking.id}/cancel",
        json={"reason": "Solicitare administrativă"},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    assert response.json()["waitlistNotified"] == 1
    db.expire_all()
    assert db.get(WaitlistEntry, first.id).status == WaitlistStatus.ACTIVE
    assert db.get(WaitlistEntry, second.id).status == WaitlistStatus.OFFERED
    offers = db.scalars(
        select(Notification.user_id).where(
            Notification.category == NotificationCategory.WAITLIST_OFFER
        )
    ).all()
    assert offers == [DARIA]


# ---------- acces ----------

ADMIN_ENDPOINTS = [
    ("GET", URL),
    ("GET", f"{URL}/export"),
    ("GET", f"{URL}/{ANDREI}"),
    ("GET", f"{URL}/{ANDREI}/bookings"),
    ("PATCH", f"{URL}/{DARIA}/access"),
]


@pytest.mark.parametrize(("method", "path"), ADMIN_ENDPOINTS)
@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins(client, db, method, path, user):
    response = client.request(
        method,
        path,
        json={"status": "suspended", "reason": "Încercare"},
        headers=headers(user),
    )
    assert response.status_code == 403
    db.expire_all()
    assert db.get(User, DARIA).access_status == AccessStatus.ACTIVE


@pytest.mark.parametrize(("method", "path"), ADMIN_ENDPOINTS)
def test_requires_authentication(client, method, path):
    assert client.request(method, path).status_code == 401
