"""KAN-80: rezervările campusului (`/admin/bookings`) și lista de așteptare
(`/admin/waitlist`), văzute de administrator.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
"""

from datetime import datetime

import pytest
from sqlalchemy import select

from app.models import (
    AuditEventType,
    AuditLogEntry,
    Booking,
    BookingStatus,
    Notification,
    NotificationCategory,
    User,
    WaitlistEntry,
    WaitlistStatus,
)
from app.models.enums import CancellationSource
from app.services import audit_service
from tests.conftest import (
    ADMIN,
    ANDREI,
    BAZIN,
    DARIA,
    ELENA,
    SALA,
    TEREN,
    VLAD,
    headers,
    make_booking,
)

URL = "/v1/admin/bookings"
WAITLIST = "/v1/admin/waitlist"


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def listing(client, **params) -> dict:
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    return response.json()


def ids(data: dict) -> list[int]:
    return [item["id"] for item in data["items"]]


def booking(db, user=ANDREI, facility=TEREN, day=8, hour=10, status=None) -> Booking:
    return make_booking(
        db,
        user,
        facility,
        datetime(2030, 1, day, hour),
        status or BookingStatus.CONFIRMED,
    )


def waiting(db, user_id, facility=TEREN, day=8, hour=10, status=None) -> WaitlistEntry:
    entry = WaitlistEntry(
        user_id=user_id,
        facility_id=facility,
        start_time=datetime(2030, 1, day, hour),
        end_time=datetime(2030, 1, day, hour + 1),
        status=status or WaitlistStatus.ACTIVE,
    )
    db.add(entry)
    db.commit()
    return entry


def cancel(client, booking_id: int, reason="Solicitare administrativă", user=ADMIN):
    return client.post(
        f"{URL}/{booking_id}/cancel", json={"reason": reason}, headers=headers(user)
    )


# ---------- filele ----------


def test_upcoming_are_active_and_not_finished_soonest_first(client, db):
    later = booking(db, day=9)
    running = booking(db, DARIA, day=7, hour=9)  # 09–10, în desfășurare
    soon = booking(db, ELENA, day=8)
    booking(db, VLAD, day=6)  # încheiată
    booking(db, ANDREI, SALA, day=8, status=BookingStatus.CANCELLED)
    data = listing(client)
    assert ids(data) == [running.id, soon.id, later.id]
    first = data["items"][0]
    assert first["code"] == f"USV-0107-{running.id}"
    assert first["user"] == {"id": DARIA, "name": "Daria Stan", "role": "student"}
    assert first["facility"]["name"] == "Teren"
    assert first["status"] == "confirmed"


def test_history_is_finished_most_recent_first(client, db):
    older = booking(db, day=3)
    recent = booking(db, DARIA, day=6)
    marked = booking(db, ELENA, day=5, status=BookingStatus.COMPLETED)
    booking(db, VLAD, day=8)  # viitoare
    booking(db, ANDREI, SALA, day=4, status=BookingStatus.CANCELLED)
    data = listing(client, tab="history")
    assert ids(data) == [recent.id, marked.id, older.id]
    assert {item["status"] for item in data["items"]} == {"completed"}


def test_cancelled_tab_most_recently_cancelled_first(client, db):
    first = booking(db, day=8)
    second = booking(db, DARIA, day=9)
    assert cancel(client, second.id).status_code == 200
    assert cancel(client, first.id).status_code == 200
    data = listing(client, tab="cancelled")
    assert ids(data) == [first.id, second.id]
    item = data["items"][0]
    assert item["status"] == "cancelled"
    assert item["cancelledBy"] == "administrator"
    assert item["cancelReason"] == "Solicitare administrativă"
    assert item["cancelledAt"] is not None


def test_counts_use_the_same_filters(client, db):
    booking(db, day=8)
    booking(db, day=9)
    booking(db, day=3)
    booking(
        db, DARIA, day=8, hour=11
    )  # alt interval: terenul are o singură rezervare pe oră
    booking(db, ANDREI, day=10, status=BookingStatus.CANCELLED)
    waiting(db, ANDREI, day=8, hour=12)
    waiting(db, DARIA, day=8, hour=12)
    data = listing(client, q="andrei")
    assert data["counts"] == {
        "upcoming": 2,
        "history": 1,
        "cancelled": 1,
        "waitlist": 1,
    }
    assert data["totalItems"] == 2


# ---------- căutarea și filtrele ----------


@pytest.mark.parametrize("q", ["andrei", "MUNTEANU", "rei mun", "  Andrei  "])
def test_search_by_name_ignores_case(client, db, q):
    mine = booking(db, ANDREI)
    booking(db, DARIA, day=9)
    assert ids(listing(client, q=q)) == [mine.id]


def test_search_ignores_diacritics(client, db):
    """„Ștefan” nu e în seed: numele lui Andrei devine „Ștefan Munteanu” pentru test."""
    user = db.get(User, ANDREI)
    original = user.first_name
    user.first_name = "Ștefan"
    db.commit()
    try:
        mine = booking(db, ANDREI)
        assert ids(listing(client, q="stefan")) == [mine.id]
        assert ids(listing(client, q="ȘTEFAN")) == [mine.id]
    finally:
        user.first_name = original
        db.commit()


def test_search_by_code(client, db):
    mine = booking(db, ANDREI, day=8)
    booking(db, DARIA, day=9)
    assert ids(listing(client, q=f"USV-0108-{mine.id}")) == [mine.id]
    assert ids(listing(client, q=f"usv-0108-{mine.id}")) == [mine.id]
    assert ids(listing(client, q="0108")) == [mine.id]


@pytest.mark.parametrize("q", ["%", "_", "\\"])
def test_like_wildcards_are_plain_text(client, db, q):
    booking(db)
    assert listing(client, q=q)["items"] == []


def test_filter_by_facility_user_and_period(client, db):
    teren = booking(db, ANDREI, TEREN, day=8)
    sala = booking(db, ANDREI, SALA, day=9)
    daria = booking(db, DARIA, TEREN, day=10)
    assert ids(listing(client, facilityId=SALA)) == [sala.id]
    assert ids(listing(client, userId=DARIA)) == [daria.id]
    assert ids(listing(client, **{"from": "2030-01-09"})) == [sala.id, daria.id]
    assert ids(listing(client, to="2030-01-09")) == [teren.id, sala.id]
    assert ids(listing(client, **{"from": "2030-01-09", "to": "2030-01-09"})) == [
        sala.id
    ]


def test_pagination(client, db):
    created = [booking(db, day=8, hour=h) for h in (10, 11, 12, 13, 14)]
    data = listing(client, page=2, pageSize=2)
    assert ids(data) == [created[2].id, created[3].id]
    assert (data["page"], data["pageSize"], data["totalItems"], data["totalPages"]) == (
        2,
        2,
        5,
        3,
    )


@pytest.mark.parametrize(
    "params",
    [
        {"tab": "toate"},
        {"from": "2030-01-10", "to": "2030-01-08"},
        {"q": "x" * 101},
        {"facilityId": 0},
        {"userId": 0},
        {"page": 0},
        {"pageSize": 101},
        {"from": "ieri"},
    ],
)
def test_invalid_list_query_is_400(client, params):
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


# ---------- detaliile ----------


def test_details_with_history_and_student_quota(client, db):
    created = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, "startTime": at(8, 10), "endTime": at(8, 11)},
        headers=headers(ANDREI),
    )
    assert created.status_code == 201, created.text
    booking(db, ANDREI, SALA, day=20)
    booking(db, ANDREI, SALA, day=21, status=BookingStatus.CANCELLED)
    booking(db, ANDREI, SALA, day=1, hour=10)  # tot ianuarie
    booking_id = created.json()["id"]

    response = client.get(f"{URL}/{booking_id}", headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["code"] == created.json()["code"]
    assert data["user"]["name"] == "Andrei Munteanu"
    assert [e["type"] for e in data["history"]] == ["reservation_confirmed"]
    assert data["history"][0]["actor"]["id"] == ANDREI
    assert data["userQuota"] == {
        "month": "2030-01",
        "included": 4,
        "used": 3,  # cea anulată nu se socotește
        "remaining": 1,
        "resetsOn": "2030-02-01",
        "priority": False,
        "limitReached": False,
        "nextPriceTier": "reduced",
        "appliesTo": "student",
    }
    assert data["usesIncludedQuota"] is True
    assert data["quotaRefunded"] is False


@pytest.mark.parametrize(
    ("user", "applies_to", "priority", "numbers", "tier"),
    [
        # Cadrele didactice au tot 4 rezervări la preț redus (cu prioritate); o
        # rezervare de dinainte de plăți (fără tarif) nu se socotește la ele.
        (ELENA, "professor", True, (4, 4, 0), "reduced"),
        # Publicul extern plătește mereu prețul întreg.
        (VLAD, "external_none", False, (None, None, 0), "full"),
    ],
)
def test_quota_for_other_roles(client, db, user, applies_to, priority, numbers, tier):
    mine = booking(db, user)
    data = client.get(f"{URL}/{mine.id}", headers=headers(ADMIN)).json()
    quota = data["userQuota"]
    assert (quota["appliesTo"], quota["priority"]) == (applies_to, priority)
    assert (quota["included"], quota["remaining"], quota["used"]) == numbers
    assert quota["nextPriceTier"] == tier
    assert data["usesIncludedQuota"] is False


def test_december_quota_resets_in_january(client, db):
    mine = make_booking(db, ANDREI, TEREN, datetime(2030, 12, 10, 10))
    quota = client.get(f"{URL}/{mine.id}", headers=headers(ADMIN)).json()["userQuota"]
    assert (quota["month"], quota["resetsOn"]) == ("2030-12", "2031-01-01")


def test_details_after_admin_cancel(client, db):
    mine = booking(db)
    assert cancel(client, mine.id).status_code == 200
    data = client.get(f"{URL}/{mine.id}", headers=headers(ADMIN)).json()
    assert data["status"] == "cancelled"
    assert data["quotaRefunded"] is True
    assert [e["type"] for e in data["history"]] == [
        "booking_cancelled",
        "quota_refunded",
        "notification_sent",
    ]


def test_past_booking_shows_completed(client, db):
    past = booking(db, day=6)
    data = client.get(f"{URL}/{past.id}", headers=headers(ADMIN)).json()
    assert data["status"] == "completed"


def test_unknown_booking_is_404(client):
    assert client.get(f"{URL}/999", headers=headers(ADMIN)).status_code == 404


# ---------- anularea administrativă ----------


def test_cancel_a_student_booking(client, db):
    mine = booking(db)
    response = cancel(client, mine.id, "  Solicitare administrativă justificată  ")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["quotaRestored"] is True
    assert data["waitlistNotified"] == 0
    assert data["booking"]["status"] == "cancelled"
    assert data["booking"]["cancelledBy"] == "administrator"
    assert data["booking"]["cancelReason"] == "Solicitare administrativă justificată"
    db.expire_all()
    stored = db.get(Booking, mine.id)
    assert stored.status == BookingStatus.CANCELLED
    assert stored.cancelled_by == CancellationSource.ADMINISTRATOR

    note = db.scalars(select(Notification)).one()
    assert note.user_id == ANDREI
    assert note.booking_id == mine.id
    assert note.category == NotificationCategory.CANCELLATION
    assert (
        note.title == f"Rezervarea USV-0108-{mine.id} a fost anulată de administrator"
    )
    assert "Motiv: Solicitare administrativă justificată." in note.body
    assert "restituită" in note.body


def test_cancel_is_logged_with_the_admin(client, db):
    mine = booking(db)
    cancel(client, mine.id)
    entries = list(db.scalars(select(AuditLogEntry).order_by(AuditLogEntry.id)))
    assert [e.type for e in entries] == [
        AuditEventType.BOOKING_CANCELLED,
        AuditEventType.QUOTA_REFUNDED,
        AuditEventType.NOTIFICATION_SENT,
    ]
    cancelled = entries[0]
    assert cancelled.actor_user_id == ADMIN
    assert cancelled.target_user_id == ANDREI
    assert cancelled.result == "Anulată de administrator"
    assert "Motiv: Solicitare administrativă" in cancelled.description
    assert entries[2].actor_user_id is None


def test_professor_gets_no_quota_back(client, db):
    mine = booking(db, ELENA)
    data = cancel(client, mine.id).json()
    assert data["quotaRestored"] is False
    note = db.scalars(select(Notification)).one()
    assert "restituită" not in note.body
    types = list(db.scalars(select(AuditLogEntry.type)))
    assert AuditEventType.QUOTA_REFUNDED not in types


def test_two_hour_rule_does_not_apply(client, db):
    """La 09:00, o rezervare de la 10:00: titularul nu mai poate anula, adminul da."""
    soon = booking(db, day=7, hour=10)
    own = client.post(
        f"/v1/bookings/{soon.id}/cancel", json={}, headers=headers(ANDREI)
    )
    assert own.status_code == 422
    assert cancel(client, soon.id).status_code == 200


def test_running_booking_can_be_cancelled(client, db):
    running = booking(db, day=7, hour=9)
    assert cancel(client, running.id).status_code == 200


def test_freed_place_goes_to_the_waitlist(client, db):
    mine = booking(db)
    entry = waiting(db, DARIA)
    data = cancel(client, mine.id).json()
    assert data["waitlistNotified"] == 1
    db.expire_all()
    assert db.get(WaitlistEntry, entry.id).status == WaitlistStatus.OFFERED


def test_slot_can_be_booked_again(client, db):
    mine = booking(db)
    cancel(client, mine.id)
    response = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, "startTime": at(8, 10), "endTime": at(8, 11)},
        headers=headers(DARIA),
    )
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("status", [BookingStatus.CANCELLED, BookingStatus.COMPLETED])
def test_inactive_booking_is_409(client, db, status):
    mine = booking(db, status=status)
    response = cancel(client, mine.id)
    assert response.status_code == 409
    assert response.json()["code"] == "BOOKING_NOT_ACTIVE"


def test_finished_booking_is_409(client, db):
    past = booking(db, day=6)
    response = cancel(client, past.id)
    assert response.status_code == 409
    assert response.json()["code"] == "BOOKING_NOT_ACTIVE"


def test_second_cancel_is_409(client, db):
    mine = booking(db)
    assert cancel(client, mine.id).status_code == 200
    assert cancel(client, mine.id).status_code == 409


@pytest.mark.parametrize("reason", ["", "ok", "   ab   ", "x" * 301, None])
def test_reason_is_required(client, db, reason):
    mine = booking(db)
    response = cancel(client, mine.id, reason)
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"
    db.expire_all()
    assert db.get(Booking, mine.id).status == BookingStatus.CONFIRMED


def test_cancel_unknown_booking_is_404(client):
    assert cancel(client, 999).status_code == 404


def test_cancel_failure_rolls_everything_back(client, db, monkeypatch):
    mine = booking(db)
    original = audit_service.AuditService.record

    def failing(self, event_type, *args, **kwargs):
        if event_type == AuditEventType.NOTIFICATION_SENT:
            raise RuntimeError("jurnal indisponibil")
        return original(self, event_type, *args, **kwargs)

    monkeypatch.setattr(audit_service.AuditService, "record", failing)
    # Eroarea neprevăzută devine 500 INTERNAL_ERROR (KAN-92).
    assert cancel(client, mine.id).status_code == 500
    db.rollback()
    db.expire_all()
    assert db.get(Booking, mine.id).status == BookingStatus.CONFIRMED
    assert db.scalars(select(Notification)).all() == []
    assert db.scalars(select(AuditLogEntry)).all() == []


# ---------- exportul ----------


def test_export_csv(client, db):
    mine = booking(db)
    booking(db, DARIA, day=3)  # istoric: nu e în fila „Viitoare”
    response = client.get(f"{URL}/export", headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["cache-control"] == "no-store"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="rezervari-upcoming-2030-01-07.csv"'
    )
    text = response.content.decode("utf-8")
    assert text.startswith("﻿")
    lines = text.lstrip("﻿").split("\r\n")
    assert lines[0] == (
        "Cod;Persoană;Rol;Facilitate;Început;Sfârșit;Status;Anulată de;Motiv anulare"
    )
    assert lines[1] == (
        f"USV-0108-{mine.id};Andrei Munteanu;Student;Teren;2030-01-08T10:00+02:00;"
        "2030-01-08T11:00+02:00;Confirmată;;"
    )
    assert lines[2] == ""  # doar o rezervare viitoare


def test_export_cancelled_is_formula_safe(client, db):
    mine = booking(db)
    cancel(client, mine.id, "=HYPERLINK(1)")
    response = client.get(
        f"{URL}/export", params={"tab": "cancelled"}, headers=headers(ADMIN)
    )
    row = response.content.decode("utf-8").split("\r\n")[1]
    assert row.endswith(";Anulată;Administrator;'=HYPERLINK(1)")


def test_export_filters(client, db):
    booking(db, ANDREI, TEREN, day=8)
    sala = booking(db, ANDREI, SALA, day=9)
    response = client.get(
        f"{URL}/export",
        params={"facilityId": SALA, "from": "2030-01-09", "to": "2030-01-09"},
        headers=headers(ADMIN),
    )
    rows = response.content.decode("utf-8").strip().split("\r\n")[1:]
    assert [row.split(";")[0] for row in rows] == [f"USV-0109-{sala.id}"]


@pytest.mark.parametrize(
    "params",
    [{"format": "xlsx"}, {"tab": "toate"}, {"from": "2030-01-10", "to": "2030-01-08"}],
)
def test_invalid_export_is_400(client, params):
    response = client.get(f"{URL}/export", params=params, headers=headers(ADMIN))
    assert response.status_code == 400


# ---------- lista de așteptare ----------


def test_waitlist_shows_who_still_waits(client, db):
    later = waiting(db, ANDREI, day=9)
    first = waiting(db, DARIA, day=8, hour=10)
    second = waiting(db, VLAD, day=8, hour=10, status=WaitlistStatus.OFFERED)
    waiting(db, ELENA, day=8, hour=11, status=WaitlistStatus.EXPIRED)
    waiting(db, ELENA, day=8, hour=12, status=WaitlistStatus.FULFILLED)
    response = client.get(WAITLIST, headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    data = response.json()
    assert ids(data) == [first.id, second.id, later.id]
    item = data["items"][0]
    assert item["user"] == {"id": DARIA, "name": "Daria Stan"}
    assert item["facility"] == {"id": TEREN, "name": "Teren"}
    assert item["position"] == 1
    assert data["items"][1]["position"] == 2
    assert data["items"][1]["status"] == "offered"
    assert data["totalItems"] == 3


def test_waitlist_filters(client, db):
    andrei = waiting(db, ANDREI, TEREN, day=8)
    daria = waiting(db, DARIA, BAZIN, day=9)

    def get(**params):
        response = client.get(WAITLIST, params=params, headers=headers(ADMIN))
        assert response.status_code == 200, response.text
        return ids(response.json())

    assert get(q="ANDREI") == [andrei.id]
    assert get(facilityId=BAZIN) == [daria.id]
    assert get(**{"from": "2030-01-09"}) == [daria.id]
    assert get(to="2030-01-08") == [andrei.id]
    assert get(q="%") == []


def test_waitlist_pagination_and_validation(client, db):
    for hour in (10, 11, 12):
        waiting(db, ANDREI, hour=hour)
    response = client.get(
        WAITLIST, params={"page": 2, "pageSize": 2}, headers=headers(ADMIN)
    )
    data = response.json()
    assert (len(data["items"]), data["totalItems"], data["totalPages"]) == (1, 3, 2)
    bad = client.get(
        WAITLIST,
        params={"from": "2030-01-10", "to": "2030-01-08"},
        headers=headers(ADMIN),
    )
    assert bad.status_code == 400


# ---------- acces ----------

ENDPOINTS = [
    ("GET", URL),
    ("GET", f"{URL}/export"),
    ("GET", f"{URL}/1"),
    ("POST", f"{URL}/1/cancel"),
    ("GET", WAITLIST),
]


@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins(client, db, method, path, user):
    booking(db)
    response = client.request(
        method, path, json={"reason": "Încercare"}, headers=headers(user)
    )
    assert response.status_code == 403
    db.expire_all()
    assert db.scalars(select(Booking.status)).one() == BookingStatus.CONFIRMED


@pytest.mark.parametrize(("method", "path"), ENDPOINTS)
def test_requires_authentication(client, method, path):
    assert client.request(method, path).status_code == 401
