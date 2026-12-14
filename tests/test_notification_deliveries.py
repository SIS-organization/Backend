"""KAN-84: livrarea notificărilor (SMS / e-mail / push) și reîncercarea.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest). Procesul
din fundal este oprit în teste; livrările se trimit explicit cu `process_due()`.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models import (
    AuditEventType,
    AuditLogEntry,
    BlockedSlot,
    DeliveryStatus,
    Incident,
    NotificationDelivery,
    WaitlistEntry,
)
from app.services import notification_worker
from app.services.notification_delivery_service import (
    NotificationDeliveryService,
    retry_delay,
)
from tests.conftest import (
    ADMIN,
    ANDREI,
    DARIA,
    FAKE_NOW,
    TEREN,
    headers,
    make_booking,
)

URL = "/v1/admin/notification-deliveries"
INCIDENTS = "/v1/admin/incidents"


def at(day: int, hour: int) -> str:
    """Ora din API pentru ianuarie 2030 (iarna: +02:00)."""
    return f"2030-01-{day:02d}T{hour:02d}:00:00+02:00"


def block(client, channels=("push", "email"), **overrides) -> dict:
    """O blocare confirmată: Teren, marți 8 ianuarie 2030, 08:00–14:00."""
    response = client.post(
        INCIDENTS,
        json={
            "facilityId": TEREN,
            "type": "repair",
            "startTime": at(8, 8),
            "endTime": at(8, 14),
            "publicReason": "Reparație la gazon",
            "notifyChannels": list(channels),
            "confirmed": True,
            **overrides,
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 201, response.text
    return response.json()


def deliveries(db) -> list[NotificationDelivery]:
    """Toate livrările, citite proaspăt din baza de date, în ordinea creării."""
    db.expire_all()
    return list(
        db.scalars(select(NotificationDelivery).order_by(NotificationDelivery.id))
    )


def process(db) -> int:
    """O rundă a procesului din fundal (cu sesiunea testului)."""
    return NotificationDeliveryService(db).process_due()


def log_count(db, event_type: AuditEventType) -> int:
    return db.scalar(
        select(func.count())
        .select_from(AuditLogEntry)
        .where(AuditLogEntry.type == event_type)
    )


@pytest.fixture
def failing(monkeypatch):
    """Canalele care eșuează la trimiterea simulată (implicit: niciunul)."""

    def set_failing(*channels: str) -> None:
        monkeypatch.setattr(
            get_settings(), "notification_simulated_failures", list(channels)
        )

    return set_failing


@pytest.fixture
def clock(monkeypatch):
    """Mută „acum” pentru serviciul de livrare (ex. peste 2 minute)."""

    def move(delta: timedelta) -> None:
        monkeypatch.setattr(
            "app.services.notification_delivery_service.now_local",
            lambda: FAKE_NOW + delta,
        )

    return move


# ---------- punerea în coadă ----------


def test_block_queues_one_delivery_per_person_and_channel(client, db):
    booking = make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    db.add(
        WaitlistEntry(
            user_id=DARIA,
            facility_id=TEREN,
            start_time=datetime(2030, 1, 8, 11),
            end_time=datetime(2030, 1, 8, 12),
        )
    )
    db.commit()
    incident = block(client, channels=("push", "email"))

    items = deliveries(db)
    assert len(items) == 4  # 2 persoane × 2 canale
    assert {d.channel for d in items} == {"push", "email"}
    assert all(d.status == DeliveryStatus.QUEUED for d in items)
    assert all(d.attempts == 0 and d.next_attempt_at == FAKE_NOW for d in items)
    references = {d.notification.user_id: d.reference for d in items}
    # Titularul: codul rezervării anulate; cel de pe lista de așteptare: intervenția.
    assert references[ANDREI] == f"USV-0108-{booking.id}"
    assert references[DARIA] == f"INC-{incident['id']}"


def test_in_app_only_queues_nothing(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("in_app",))
    assert deliveries(db) == []


def test_duplicate_channels_are_queued_once(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("sms", "sms", "in_app"))
    assert [d.channel for d in deliveries(db)] == ["sms"]


def test_rejected_block_queues_nothing(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    response = client.post(
        INCIDENTS,
        json={
            "facilityId": TEREN,
            "type": "repair",
            "startTime": at(8, 8),
            "endTime": at(8, 14),
            "publicReason": "Reparație la gazon",
            "confirmed": False,
        },
        headers=headers(ADMIN),
    )
    assert response.status_code == 422
    assert deliveries(db) == []


def test_early_reopening_announcement_is_queued_too(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 11))
    incident = block(client, channels=("sms",))
    response = client.post(
        f"{INCIDENTS}/{incident['id']}/reopen",
        json={"reopenFrom": at(8, 11), "safetyConfirmed": True},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200, response.text
    items = deliveries(db)
    # Anularea rezervării și anunțul redeschiderii, ambele pe SMS.
    assert len(items) == 2
    assert items[1].reference == f"INC-{incident['id']}"


# ---------- trimiterea automată ----------


def test_due_deliveries_are_sent(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push", "email"))
    assert process(db) == 2
    for delivery in deliveries(db):
        assert delivery.status == DeliveryStatus.SENT
        assert delivery.attempts == 1
        assert delivery.sent_at == FAKE_NOW
        assert delivery.next_attempt_at is None
        assert delivery.last_error is None
    assert process(db) == 0  # nimic nu se trimite de două ori


def test_failed_attempt_is_retried_later(client, db, failing, clock):
    failing("email")
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push", "email"))
    process(db)

    by_channel = {d.channel: d for d in deliveries(db)}
    assert by_channel["push"].status == DeliveryStatus.SENT
    email = by_channel["email"]
    assert email.status == DeliveryStatus.RETRYING
    assert email.attempts == 1
    assert email.last_error == "Serverul de E-mail nu a răspuns la timp."
    assert email.next_attempt_at == FAKE_NOW + timedelta(minutes=1)

    # Înainte de ora reîncercării nu se trimite nimic.
    clock(timedelta(seconds=30))
    assert process(db) == 0
    # După: a doua încercare, apoi pauza crește la 5 minute.
    clock(timedelta(minutes=1))
    assert process(db) == 1
    email = deliveries(db)[1]
    assert email.attempts == 2
    assert email.next_attempt_at == FAKE_NOW + timedelta(minutes=6)


def test_retry_delays_grow_and_stop_at_an_hour():
    assert [retry_delay(n) for n in (1, 2, 3, 4, 9)] == [
        timedelta(minutes=1),
        timedelta(minutes=5),
        timedelta(minutes=15),
        timedelta(minutes=60),
        timedelta(minutes=60),
    ]


def test_delivery_fails_after_the_last_attempt(client, db, failing, clock):
    failing("sms")
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("sms",))
    limit = get_settings().notification_max_attempts
    for _ in range(limit):
        clock(timedelta(days=1) * (_ + 1))  # mereu după ora reîncercării
        assert process(db) == 1

    delivery = deliveries(db)[0]
    assert delivery.status == DeliveryStatus.FAILED
    assert delivery.attempts == limit
    assert delivery.next_attempt_at is None
    clock(timedelta(days=30))
    assert process(db) == 0  # nu mai intră singură în coadă
    assert log_count(db, AuditEventType.NOTIFICATION_FAILED) == 1
    entry = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.NOTIFICATION_FAILED
        )
    ).one()
    assert entry.actor_user_id is None  # acțiune a sistemului
    assert entry.target_user_id == ANDREI
    assert entry.facility_id == TEREN
    assert entry.reference == delivery.reference


def test_worker_round_uses_its_own_session(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push",))
    assert notification_worker.run_once() == 1
    assert deliveries(db)[0].status == DeliveryStatus.SENT


# ---------- GET /admin/notification-deliveries ----------


def test_list_requires_an_administrator(client):
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers=headers(ANDREI)).status_code == 403
    assert client.get(f"{URL}/1", headers=headers(ANDREI)).status_code == 403
    response = client.post(f"{URL}/1/retry", headers=headers(ANDREI))
    assert response.status_code == 403


def test_list_shows_pending_first_with_count(client, db, failing):
    failing("email")
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push", "email"))
    process(db)

    response = client.get(URL, headers=headers(ADMIN))
    assert response.status_code == 200
    data = response.json()
    assert data["totalItems"] == 2
    assert data["pendingRetryCount"] == 1
    assert [item["channel"] for item in data["items"]] == ["email", "push"]
    email = data["items"][0]
    assert set(email) == {
        "id",
        "notificationId",
        "channel",
        "status",
        "reference",
        "attempts",
        "lastError",
        "nextAttemptAt",
        "createdAt",
    }
    assert email["status"] == "retrying"
    assert email["attempts"] == 1
    assert email["nextAttemptAt"] == "2030-01-07T09:01:00+02:00"
    assert email["lastError"] == "Serverul de E-mail nu a răspuns la timp."


def test_list_filters(client, db, failing):
    failing("email")
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push", "email", "sms"))
    process(db)

    def items(**params) -> list[dict]:
        response = client.get(URL, params=params, headers=headers(ADMIN))
        assert response.status_code == 200, response.text
        return response.json()["items"]

    assert [i["channel"] for i in items(status="retrying")] == ["email"]
    assert [i["channel"] for i in items(channel="sms")] == ["sms"]
    assert items(channel="in_app") == []
    # Ziua creării (ora locală a bazei de date).
    created = deliveries(db)[0].created_at.date().isoformat()
    assert len(items(date=created)) == 3
    assert items(date="2001-01-01") == []
    # `pendingRetryCount` nu depinde de filtre.
    response = client.get(URL, params={"channel": "sms"}, headers=headers(ADMIN))
    assert response.json()["pendingRetryCount"] == 1


def test_list_pagination(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push", "email", "sms"))
    response = client.get(
        URL, params={"page": 2, "pageSize": 2}, headers=headers(ADMIN)
    )
    data = response.json()
    assert data["page"] == 2
    assert data["pageSize"] == 2
    assert data["totalPages"] == 2
    assert len(data["items"]) == 1


@pytest.mark.parametrize(
    "params",
    [
        {"status": "lost"},
        {"channel": "fax"},
        {"date": "ieri"},
        {"page": 0},
        {"pageSize": 101},
    ],
)
def test_invalid_filters_are_rejected(client, params):
    response = client.get(URL, params=params, headers=headers(ADMIN))
    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION_ERROR"


# ---------- GET /admin/notification-deliveries/{id} ----------


def test_get_delivery(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push",))
    delivery = deliveries(db)[0]
    response = client.get(f"{URL}/{delivery.id}", headers=headers(ADMIN))
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == delivery.id
    assert body["notificationId"] == delivery.notification_id
    assert body["status"] == "queued"
    assert body["reference"] == delivery.reference


@pytest.mark.parametrize("delivery_id", ["999999", "0", "-1", "abc", "9" * 20])
def test_get_unknown_or_invalid_delivery(client, delivery_id):
    response = client.get(f"{URL}/{delivery_id}", headers=headers(ADMIN))
    expected = 404 if delivery_id == "999999" else 400
    assert response.status_code == expected


# ---------- POST /admin/notification-deliveries/{id}/retry ----------


def test_retry_sends_now_and_is_logged(client, db, failing):
    failing("email")
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    incident = block(client, channels=("email",))
    process(db)
    delivery = deliveries(db)[0]

    failing()  # serverul de e-mail și-a revenit
    response = client.post(f"{URL}/{delivery.id}/retry", headers=headers(ADMIN))
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "sent"
    assert body["attempts"] == 2
    assert body["lastError"] is None
    assert body["nextAttemptAt"] is None

    entry = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.NOTIFICATION_RETRIED
        )
    ).one()
    assert entry.actor_user_id == ADMIN
    assert entry.target_user_id == ANDREI
    assert entry.facility_id == TEREN
    assert entry.incident_id == incident["id"]
    assert entry.result == "Trimisă"

    # A doua apăsare: deja trimisă.
    again = client.post(f"{URL}/{delivery.id}/retry", headers=headers(ADMIN))
    assert again.status_code == 409
    assert again.json()["code"] == "ALREADY_DELIVERED"


def test_retry_of_a_queued_delivery_sends_it(client, db):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push",))
    delivery = deliveries(db)[0]
    response = client.post(f"{URL}/{delivery.id}/retry", headers=headers(ADMIN))
    assert response.status_code == 202
    assert response.json()["status"] == "sent"
    assert process(db) == 0  # procesul din fundal nu o mai trimite o dată


def test_failed_retry_keeps_the_delivery_in_the_queue(client, db, failing):
    failing("email")
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("email",))
    process(db)
    delivery = deliveries(db)[0]

    response = client.post(f"{URL}/{delivery.id}/retry", headers=headers(ADMIN))
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "retrying"
    assert body["attempts"] == 2
    assert body["nextAttemptAt"] == "2030-01-07T09:05:00+02:00"
    entry = db.scalars(
        select(AuditLogEntry).where(
            AuditLogEntry.type == AuditEventType.NOTIFICATION_RETRIED
        )
    ).one()
    assert entry.result == "Eșuată din nou"


def test_failed_delivery_can_be_retried_manually(client, db, failing, clock):
    failing("sms")
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("sms",))
    limit = get_settings().notification_max_attempts
    for step in range(limit):
        clock(timedelta(days=step + 1))
        process(db)
    delivery = deliveries(db)[0]
    assert delivery.status == DeliveryStatus.FAILED

    # Tot eșuează: rămâne `failed`, fără o nouă intrare „Notificare eșuată”.
    response = client.post(f"{URL}/{delivery.id}/retry", headers=headers(ADMIN))
    assert response.json()["status"] == "failed"
    assert response.json()["attempts"] == limit + 1
    assert log_count(db, AuditEventType.NOTIFICATION_FAILED) == 1

    failing()
    response = client.post(f"{URL}/{delivery.id}/retry", headers=headers(ADMIN))
    assert response.json()["status"] == "sent"
    assert log_count(db, AuditEventType.NOTIFICATION_RETRIED) == 2


def test_retry_does_not_touch_the_blocked_facility(client, db, failing):
    failing("email")
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    incident = block(client, channels=("email",))
    process(db)
    failing()
    delivery = deliveries(db)[0]
    client.post(f"{URL}/{delivery.id}/retry", headers=headers(ADMIN))

    db.expire_all()
    assert db.get(Incident, incident["id"]).status.value == "active"
    assert (
        db.scalar(
            select(func.count())
            .select_from(BlockedSlot)
            .where(BlockedSlot.incident_id == incident["id"])
        )
        == 1
    )


def test_retry_unknown_delivery(client):
    response = client.post(f"{URL}/999999/retry", headers=headers(ADMIN))
    assert response.status_code == 404


def test_simultaneous_retries_send_once(client, db, monkeypatch):
    """Două „Reîncearcă acum” în același timp: o singură trimitere, a doua → 409."""
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 8, 10))
    block(client, channels=("push",))
    delivery = deliveries(db)[0]
    sent = []

    class SlowSender:
        def send(self, item):
            time.sleep(0.3)  # cât timp prima trimitere ține livrarea blocată
            sent.append(item.id)

    monkeypatch.setattr(
        "app.services.notification_delivery_service.get_sender", SlowSender
    )

    def retry() -> int:
        url = f"{URL}/{delivery.id}/retry"
        return client.post(url, headers=headers(ADMIN)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(lambda _: retry(), range(2)))
    assert codes == [202, 409]
    assert sent == [delivery.id]
