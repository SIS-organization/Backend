"""KAN-82: administrarea facilităților (`/admin/facilities`).

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest).
Seed: Teren (1), Sală fitness (2), Bazin (3, capacitate 4), Sală de sport (4),
toate cu programul 08:00–21:00.
"""

from datetime import datetime

import pytest
from sqlalchemy import func, select

from app.models import (
    AuditEventType,
    AuditLogEntry,
    BookingStatus,
    Facility,
    FacilityType,
    Notification,
    NotificationCategory,
    WaitlistEntry,
    WaitlistStatus,
)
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

URL = "/v1/admin/facilities"
OMIT = object()  # marchează un câmp scos din corp


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def body(**overrides) -> dict:
    """O facilitate validă: teren de tenis, 09:00–18:00."""
    data = {
        "name": "Teren de tenis",
        "description": "Două terenuri cu zgură",
        "campus": "Campus Nord",
        "imageUrl": "https://usv.ro/img/tenis.jpg",
        "sports": ["tennis"],
        "amenities": ["changing_rooms", "floodlights"],
        "openingTime": "09:00",
        "closingTime": "18:00",
        "fullPrice": 30,
        "reducedPrice": 12.5,
    }
    data.update(overrides)
    return {key: value for key, value in data.items() if value is not OMIT}


def seed_body(facility: Facility, **overrides) -> dict:
    """Corpul PUT care repetă exact datele actuale ale unei facilități."""
    data = {
        "name": facility.name,
        "description": facility.description,
        "campus": facility.location,
        "sports": list(facility.sports),
        "amenities": list(facility.amenities),
        "openingTime": f"{facility.opening_time:%H:%M}",
        "closingTime": f"{facility.closing_time:%H:%M}",
        "fullPrice": float(facility.full_price),
        "reducedPrice": float(facility.reduced_price),
    }
    data.update(overrides)
    return {key: value for key, value in data.items() if value is not OMIT}


def create(client, user=ADMIN, **overrides):
    return client.post(URL, json=body(**overrides), headers=headers(user))


def created(client, **overrides) -> dict:
    response = create(client, **overrides)
    assert response.status_code == 201, response.text
    return response.json()


def update(client, facility_id: int, payload: dict, user=ADMIN):
    return client.put(f"{URL}/{facility_id}", json=payload, headers=headers(user))


def deactivate(client, facility_id: int, user=ADMIN):
    return client.delete(f"{URL}/{facility_id}", headers=headers(user))


def book(client, facility: int, day=8, hour=10, user=ANDREI):
    return client.post(
        "/v1/bookings",
        json={
            "facilityId": facility,
            "startTime": at(day, hour),
            "endTime": at(day, hour + 1),
        },
        headers=headers(user),
    )


def catalog(client) -> dict[int, dict]:
    response = client.get("/v1/facilities", headers=headers(ANDREI))
    assert response.status_code == 200, response.text
    return {item["id"]: item for item in response.json()["items"]}


def audit_entries(db, event_type: AuditEventType) -> list[AuditLogEntry]:
    db.expire_all()
    return list(
        db.scalars(
            select(AuditLogEntry)
            .where(AuditLogEntry.type == event_type)
            .order_by(AuditLogEntry.id)
        )
    )


def facility_count(db) -> int:
    return db.scalar(select(func.count()).select_from(Facility))


def fail_audit(monkeypatch) -> None:
    def failing(self, *args, **kwargs):
        raise RuntimeError("jurnal indisponibil")

    monkeypatch.setattr(audit_service.AuditService, "record", failing)


# ---------- creare ----------


def test_create_returns_the_facility(client, db):
    data = created(client)
    assert data["name"] == "Teren de tenis"
    assert data["campus"] == "Campus Nord"
    assert data["description"] == "Două terenuri cu zgură"
    assert data["imageUrl"] == "https://usv.ro/img/tenis.jpg"
    assert data["sports"] == [{"code": "tennis", "label": "Tenis"}]
    assert data["amenities"] == [
        {"code": "changing_rooms", "label": "Vestiare"},
        {"code": "floodlights", "label": "Nocturnă"},
    ]
    assert (data["openingTime"], data["closingTime"]) == ("09:00", "18:00")
    assert data["status"] == "operational"
    assert data["slotDurationMinutes"] == 60
    assert data["type"] == "sports_hall" and data["capacity"] == 1
    # acum = luni 09:00, deci primul interval liber este chiar acum
    assert data["nextFreeSlot"]["startTime"] == at(7, 9)

    facility = db.get(Facility, data["id"])
    assert facility.is_active and facility.sports == ["tennis"]
    assert catalog(client)[data["id"]]["name"] == "Teren de tenis"


def test_optional_fields_get_defaults(client):
    data = created(
        client,
        description=OMIT,
        campus=OMIT,
        imageUrl=OMIT,
        amenities=OMIT,
    )
    assert data["campus"] == "Campus USV"
    assert data["description"] == ""
    assert data["imageUrl"] is None
    assert data["amenities"] == []
    assert data["capacity"] == 1


def test_capacity_extension(client):
    assert created(client, capacity=6)["capacity"] == 6


@pytest.mark.parametrize(
    ("sports", "expected"),
    [
        (["football"], FacilityType.FOOTBALL_FIELD),
        (["fitness"], FacilityType.GYM),
        (["swimming"], FacilityType.SWIMMING_POOL),
        (["volleyball", "swimming"], FacilityType.SPORTS_HALL),
    ],
)
def test_type_follows_the_main_sport(client, sports, expected):
    assert created(client, sports=sports)["type"] == expected.value


def test_repeated_codes_count_once(client):
    data = created(
        client,
        sports=["tennis", "tennis", "volleyball"],
        amenities=["showers", "showers"],
    )
    assert [s["code"] for s in data["sports"]] == ["tennis", "volleyball"]
    assert [a["code"] for a in data["amenities"]] == ["showers"]


def test_text_is_cleaned(client):
    data = created(client, name="  Teren   de   tenis  ", campus="  Campus Nord ")
    assert data["name"] == "Teren de tenis"
    assert data["campus"] == "Campus Nord"


def test_new_facility_can_be_booked_within_its_hours(client):
    facility = created(client)["id"]
    assert book(client, facility, hour=10).status_code == 201
    for hour in (8, 18):  # înainte de deschidere / după închidere
        response = book(client, facility, hour=hour)
        assert response.status_code == 422
        assert response.json()["code"] == "OUTSIDE_OPENING_HOURS"


def test_new_facility_calendar_uses_its_hours(client):
    facility = created(client)["id"]
    response = client.get(
        f"/v1/facilities/{facility}/availability",
        params={"from": "2030-01-08", "to": "2030-01-08"},
        headers=headers(ANDREI),
    )
    assert response.status_code == 200, response.text
    day = response.json()["days"][0]
    assert (day["open"], day["close"]) == ("09:00", "18:00")
    assert len(day["slots"]) == 9  # 09:00 … 17:00
    assert day["slots"][0]["startTime"] == at(8, 9)


def test_catalog_filters_use_the_saved_sports_and_amenities(client):
    facility = created(client)["id"]
    found = client.get(
        "/v1/facilities",
        params={"sport": "tennis", "amenities": "floodlights"},
        headers=headers(ANDREI),
    ).json()
    assert [item["id"] for item in found["items"]] == [facility]
    by_text = client.get(
        "/v1/facilities", params={"q": "tenis"}, headers=headers(ANDREI)
    ).json()
    assert [item["id"] for item in by_text["items"]] == [facility]


@pytest.mark.parametrize(
    "name", ["Sală de sport", "sala de sport", "  SALA   DE  SPORT ", "Sala de Sport"]
)
def test_name_must_be_unique(client, db, name):
    before = facility_count(db)
    response = create(client, name=name)
    assert response.status_code == 409
    assert response.json()["code"] == "FACILITY_NAME_TAKEN"
    assert facility_count(db) == before


def test_name_of_a_deactivated_facility_stays_taken(client):
    facility = created(client)["id"]
    assert deactivate(client, facility).status_code == 204
    response = create(client)
    assert response.status_code == 409
    assert response.json()["code"] == "FACILITY_NAME_TAKEN"


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": OMIT},
        {"name": "A"},
        {"name": "x" * 101},
        {"name": "Teren\x00ascuns"},
        {"name": "Teren\x1b[31m"},
        {"description": "x" * 501},
        {"description": "Text\x07"},
        {"campus": "C"},
        {"campus": "x" * 151},
        {"sports": OMIT},
        {"sports": []},
        {"sports": ["quidditch"]},
        {"amenities": ["sauna"]},
        {"openingTime": OMIT},
        {"closingTime": OMIT},
        {"openingTime": "8:00"},
        {"openingTime": "24:00"},
        {"openingTime": "08:30"},
        {"closingTime": "17:59"},
        {"openingTime": "18:00", "closingTime": "09:00"},
        {"openingTime": "10:00", "closingTime": "10:00"},
        {"imageUrl": "javascript:alert(1)"},
        {"imageUrl": "data:image/png;base64,AAAA"},
        {"imageUrl": "ftp://usv.ro/img.jpg"},
        {"imageUrl": "https://" + "a" * 500 + ".ro"},
        {"capacity": 0},
        {"capacity": 51},
        {"isActive": False},
        {"id": 99},
        {"type": "gym"},
    ],
)
def test_invalid_body_is_400(client, db, overrides):
    before = facility_count(db)
    response = create(client, **overrides)
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert facility_count(db) == before


def test_description_may_have_several_lines(client):
    text = "Teren cu zgură.\nVestiare la etaj."
    assert created(client, description=text)["description"] == text


def test_create_is_logged(client, db):
    data = created(client)
    [entry] = audit_entries(db, AuditEventType.FACILITY_CREATED)
    assert entry.actor_user_id == ADMIN
    assert entry.facility_id == data["id"]
    assert entry.reference == f"FAC-{data['id']}"
    assert entry.title == "Facilitate adăugată"
    assert entry.result == "Adăugată"
    assert entry.description == (
        "Teren de tenis · Tenis · Program 09:00–18:00 · Capacitate 1 · "
        "Preț 30,00 lei, redus 12,50 lei"
    )


def test_create_appears_in_the_audit_api(client):
    created(client)
    response = client.get(
        "/v1/admin/audit-log",
        params={"type": "facility_created"},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    [entry] = response.json()["items"]
    assert entry["actor"]["id"] == ADMIN


def test_create_rolls_back_when_the_log_fails(client, db, monkeypatch):
    before = facility_count(db)
    fail_audit(monkeypatch)
    # Eroarea neprevăzută devine 500 INTERNAL_ERROR (KAN-92).
    assert create(client).status_code == 500
    db.rollback()
    assert facility_count(db) == before


# ---------- actualizare ----------


def test_update_replaces_the_data(client, db):
    response = update(
        client,
        TEREN,
        body(name="Teren sintetic", sports=["football", "tennis"], capacity=2),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["id"] == TEREN
    assert data["name"] == "Teren sintetic"
    assert [s["code"] for s in data["sports"]] == ["football", "tennis"]
    assert (data["openingTime"], data["closingTime"]) == ("09:00", "18:00")
    assert data["capacity"] == 2
    assert data["type"] == "football_field"

    [entry] = audit_entries(db, AuditEventType.FACILITY_UPDATED)
    assert entry.actor_user_id == ADMIN and entry.facility_id == TEREN
    assert entry.reference == f"FAC-{TEREN}"
    assert entry.description.startswith("Teren sintetic · Nume: Teren → Teren sintetic")
    assert "Program: 08:00–21:00 → 09:00–18:00" in entry.description
    assert "Capacitate: 1 → 2" in entry.description
    assert "Sporturi: Fotbal → Fotbal, Tenis" in entry.description


def test_type_changes_with_the_main_sport(client, db):
    facility = db.get(Facility, TEREN)
    response = update(client, TEREN, seed_body(facility, sports=["swimming"]))
    assert response.status_code == 200, response.text
    assert response.json()["type"] == "swimming_pool"


def test_put_without_capacity_keeps_it(client, db):
    facility = db.get(Facility, BAZIN)
    response = update(client, BAZIN, seed_body(facility, name="Bazin olimpic"))
    assert response.status_code == 200, response.text
    assert response.json()["capacity"] == 4


def test_put_clears_omitted_optional_fields(client, db):
    facility = created(client)["id"]
    response = update(
        client,
        facility,
        body(description=OMIT, imageUrl=OMIT, amenities=OMIT, campus=OMIT),
    )
    data = response.json()
    assert data["description"] == "" and data["imageUrl"] is None
    assert data["amenities"] == [] and data["campus"] == "Campus USV"


def test_update_without_changes_is_not_logged(client, db):
    facility = db.get(Facility, SALA)
    response = update(client, SALA, seed_body(facility))
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Sală de sport"
    assert audit_entries(db, AuditEventType.FACILITY_UPDATED) == []


def test_own_name_can_change_case(client, db):
    facility = db.get(Facility, TEREN)
    response = update(client, TEREN, seed_body(facility, name="TEREN"))
    assert response.status_code == 200, response.text
    assert response.json()["name"] == "TEREN"


def test_cannot_take_another_name(client, db):
    facility = db.get(Facility, TEREN)
    response = update(client, TEREN, seed_body(facility, name="bazin"))
    assert response.status_code == 409
    assert response.json()["code"] == "FACILITY_NAME_TAKEN"
    db.expire_all()
    assert db.get(Facility, TEREN).name == "Teren"


def test_update_unknown_facility_is_404(client):
    assert update(client, 999, body()).status_code == 404


@pytest.mark.parametrize("facility_id", ["0", "-1", "abc", "99999999999"])
def test_invalid_id_is_400(client, facility_id):
    response = client.put(f"{URL}/{facility_id}", json=body(), headers=headers(ADMIN))
    assert response.status_code == 400
    response = client.delete(f"{URL}/{facility_id}", headers=headers(ADMIN))
    assert response.status_code == 400


def test_invalid_update_body_is_400(client):
    response = update(client, TEREN, body(sports=[]))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


def test_new_hours_apply_to_bookings(client, db):
    facility = db.get(Facility, TEREN)
    payload = seed_body(facility, openingTime="10:00", closingTime="16:00")
    assert update(client, TEREN, payload).status_code == 200
    assert book(client, TEREN, hour=9).json()["code"] == "OUTSIDE_OPENING_HOURS"
    assert book(client, TEREN, hour=16).json()["code"] == "OUTSIDE_OPENING_HOURS"
    assert book(client, TEREN, hour=15).status_code == 201


def test_hours_cannot_leave_out_a_booking(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 19))
    facility = db.get(Facility, TEREN)
    response = update(client, TEREN, seed_body(facility, closingTime="18:00"))
    assert response.status_code == 409
    problem = response.json()
    assert problem["code"] == "FACILITY_HOURS_CONFLICT"
    assert problem["extensions"] == {"affectedBookings": 1, "affectedActivities": 0}
    db.expire_all()
    assert f"{db.get(Facility, TEREN).closing_time:%H:%M}" == "21:00"


def test_hours_ignore_finished_and_cancelled_bookings(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 4, 19))  # trecută
    make_booking(
        db, DARIA, TEREN, datetime(2030, 1, 8, 19), status=BookingStatus.CANCELLED
    )
    facility = db.get(Facility, TEREN)
    response = update(client, TEREN, seed_body(facility, closingTime="18:00"))
    assert response.status_code == 200, response.text


def test_hours_cannot_leave_out_an_activity(client, db):
    activity = client.post(
        "/v1/admin/activities",
        json={
            "name": "Curs de dimineață",
            "type": "course",
            "facilityId": SALA,
            "organizer": "FEFS",
            "startTime": at(9, 8),
            "endTime": at(9, 10),
            "recurrence": {"frequency": "none", "until": None},
        },
        headers=headers(ADMIN),
    )
    assert activity.status_code == 201, activity.text
    facility = db.get(Facility, SALA)
    response = update(client, SALA, seed_body(facility, openingTime="09:00"))
    assert response.status_code == 409
    assert response.json()["extensions"] == {
        "affectedBookings": 0,
        "affectedActivities": 1,
    }


def test_activity_must_fit_the_new_hours(client, db):
    facility = db.get(Facility, SALA)
    payload = seed_body(facility, openingTime="10:00")
    assert update(client, SALA, payload).status_code == 200
    response = client.post(
        "/v1/admin/activities",
        json={
            "name": "Curs de dimineață",
            "type": "course",
            "facilityId": SALA,
            "organizer": "FEFS",
            "startTime": at(9, 8),
            "endTime": at(9, 10),
            "recurrence": {"frequency": "none", "until": None},
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_TIME_RANGE"


def test_schedule_is_cut_to_the_facility_hours(client, db):
    facility = db.get(Facility, TEREN)
    payload = seed_body(facility, openingTime="10:00", closingTime="18:00")
    assert update(client, TEREN, payload).status_code == 200
    closure = client.post(
        "/v1/admin/incidents",
        json={
            "facilityId": TEREN,
            "type": "repair",
            "startTime": at(8, 6),
            "endTime": at(10, 6),
            "publicReason": "Lucrări la instalație",
            "confirmed": True,
        },
        headers=headers(ADMIN),
    )
    assert closure.status_code == 201, closure.text
    response = client.get(
        "/v1/admin/schedule", params={"date": "2030-01-09"}, headers=headers(ADMIN)
    )
    [entry] = response.json()["entries"]
    assert (entry["startTime"], entry["endTime"]) == (at(9, 10), at(9, 18))


def test_capacity_cannot_drop_below_bookings(client, db):
    for user in (ANDREI, DARIA, ELENA):
        make_booking(db, user, BAZIN, datetime(2030, 1, 8, 10))
    facility = db.get(Facility, BAZIN)
    response = update(client, BAZIN, seed_body(facility, capacity=2))
    assert response.status_code == 409
    problem = response.json()
    assert problem["code"] == "FACILITY_CAPACITY_CONFLICT"
    assert problem["extensions"] == {"maxConcurrentBookings": 3}
    assert update(client, BAZIN, seed_body(facility, capacity=3)).status_code == 200


def test_more_capacity_is_offered_to_the_waitlist(client, db):
    make_booking(db, ELENA, TEREN, datetime(2030, 1, 8, 10))
    entry = WaitlistEntry(
        user_id=ANDREI,
        facility_id=TEREN,
        start_time=datetime(2030, 1, 8, 10),
        end_time=datetime(2030, 1, 8, 11),
    )
    db.add(entry)
    db.commit()
    facility = db.get(Facility, TEREN)
    response = update(client, TEREN, seed_body(facility, capacity=2))
    assert response.status_code == 200, response.text
    db.expire_all()
    assert db.get(WaitlistEntry, entry.id).status == WaitlistStatus.OFFERED
    offers = db.scalars(
        select(Notification.user_id).where(
            Notification.category == NotificationCategory.WAITLIST_OFFER
        )
    ).all()
    assert offers == [ANDREI]
    [log] = audit_entries(db, AuditEventType.FACILITY_UPDATED)
    assert log.description.endswith("· 1 oferte din lista de așteptare")


def test_update_rolls_back_when_the_log_fails(client, db, monkeypatch):
    fail_audit(monkeypatch)
    # Eroarea neprevăzută devine 500 INTERNAL_ERROR (KAN-92).
    assert update(client, TEREN, body(name="Teren nou")).status_code == 500
    db.rollback()
    db.expire_all()
    assert db.get(Facility, TEREN).name == "Teren"


# ---------- dezactivare ----------


def test_deactivate(client, db):
    response = deactivate(client, TEREN)
    assert response.status_code == 204
    assert response.content == b""
    db.expire_all()
    facility = db.get(Facility, TEREN)
    assert facility is not None and facility.is_active is False
    assert catalog(client)[TEREN]["status"] == "closed"

    [entry] = audit_entries(db, AuditEventType.FACILITY_DEACTIVATED)
    assert entry.actor_user_id == ADMIN and entry.facility_id == TEREN
    assert (entry.title, entry.result) == ("Facilitate dezactivată", "Dezactivată")
    assert entry.reference == f"FAC-{TEREN}"


def test_deactivated_facility_cannot_be_booked(client):
    deactivate(client, TEREN)
    response = book(client, TEREN)
    assert response.status_code == 409
    assert response.json()["code"] == "FACILITY_UNDER_MAINTENANCE"
    availability = client.get(
        f"/v1/facilities/{TEREN}/availability",
        params={"from": "2030-01-08", "to": "2030-01-08"},
        headers=headers(ANDREI),
    ).json()
    assert {slot["status"] for slot in availability["days"][0]["slots"]} == {"closed"}


def test_deactivated_facility_has_no_waitlist(client):
    deactivate(client, TEREN)
    response = client.post(
        "/v1/waitlist",
        json={"facilityId": TEREN, "startTime": at(8, 10), "endTime": at(8, 11)},
        headers=headers(ANDREI),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "WAITLIST_NOT_AVAILABLE_FOR_BLOCKED_SLOT"


def test_history_stays_after_deactivation(client, db):
    past = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 4, 10))
    deactivate(client, TEREN)
    history = client.get(
        "/v1/bookings", params={"scope": "history"}, headers=headers(ANDREI)
    ).json()
    assert [item["id"] for item in history["items"]] == [past.id]
    assert history["items"][0]["facility"]["name"] == "Teren"
    admin_view = client.get(
        f"/v1/admin/bookings/{past.id}", headers=headers(ADMIN)
    ).json()
    assert admin_view["facility"]["id"] == TEREN


def test_future_bookings_block_deactivation(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    response = deactivate(client, TEREN)
    assert response.status_code == 409
    problem = response.json()
    assert problem["code"] == "FACILITY_HAS_FUTURE_BOOKINGS"
    assert problem["extensions"] == {"futureBookings": 1}
    db.expire_all()
    assert db.get(Facility, TEREN).is_active is True
    assert audit_entries(db, AuditEventType.FACILITY_DEACTIVATED) == []


def test_booking_in_progress_blocks_deactivation(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 7, 9))  # acum, 09:00–10:00
    assert deactivate(client, TEREN).status_code == 409


def test_finished_and_cancelled_bookings_do_not_block(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 7, 8))  # 08:00–09:00, încheiată
    make_booking(
        db, DARIA, TEREN, datetime(2030, 1, 8, 10), status=BookingStatus.CANCELLED
    )
    assert deactivate(client, TEREN).status_code == 204


def test_deactivation_closes_the_waitlist(client, db):
    entry = WaitlistEntry(
        user_id=ANDREI,
        facility_id=TEREN,
        start_time=datetime(2030, 1, 8, 10),
        end_time=datetime(2030, 1, 8, 11),
    )
    other = WaitlistEntry(
        user_id=DARIA,
        facility_id=BAZIN,
        start_time=datetime(2030, 1, 8, 10),
        end_time=datetime(2030, 1, 8, 11),
    )
    db.add_all([entry, other])
    db.commit()
    assert deactivate(client, TEREN).status_code == 204
    db.expire_all()
    assert db.get(WaitlistEntry, entry.id).status == WaitlistStatus.EXPIRED
    assert db.get(WaitlistEntry, other.id).status == WaitlistStatus.ACTIVE
    [log] = audit_entries(db, AuditEventType.FACILITY_DEACTIVATED)
    assert log.description == "Teren · 1 intrări din lista de așteptare închise"


def test_already_inactive_is_409(client):
    assert deactivate(client, TEREN).status_code == 204
    response = deactivate(client, TEREN)
    assert response.status_code == 409
    assert response.json()["code"] == "FACILITY_ALREADY_INACTIVE"


def test_deactivate_unknown_facility_is_404(client):
    assert deactivate(client, 999).status_code == 404


def test_deactivated_facility_can_still_be_edited(client, db):
    deactivate(client, TEREN)
    facility = db.get(Facility, TEREN)
    response = update(client, TEREN, seed_body(facility, name="Teren vechi"))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "closed"


def test_deactivate_rolls_back_when_the_log_fails(client, db, monkeypatch):
    fail_audit(monkeypatch)
    # Eroarea neprevăzută devine 500 INTERNAL_ERROR (KAN-92).
    assert deactivate(client, TEREN).status_code == 500
    db.rollback()
    db.expire_all()
    assert db.get(Facility, TEREN).is_active is True


# ---------- acces ----------

ADMIN_ENDPOINTS = [
    ("POST", URL),
    ("PUT", f"{URL}/{TEREN}"),
    ("DELETE", f"{URL}/{TEREN}"),
]


@pytest.mark.parametrize(("method", "path"), ADMIN_ENDPOINTS)
@pytest.mark.parametrize("user", [ANDREI, ELENA, VLAD])
def test_only_admins(client, db, method, path, user):
    before = facility_count(db)
    response = client.request(
        method, path, json=body(name="Teren pirat"), headers=headers(user)
    )
    assert response.status_code == 403
    db.expire_all()
    assert facility_count(db) == before
    facility = db.get(Facility, TEREN)
    assert facility.name == "Teren" and facility.is_active is True


@pytest.mark.parametrize(("method", "path"), ADMIN_ENDPOINTS)
def test_requires_authentication(client, method, path):
    assert client.request(method, path, json=body()).status_code == 401
