"""KAN-49: e-mailurile despre rezervări (confirmare, anulare, reminder) și
trimiterea lor prin SMTP.

„Acum” în teste: luni, 7 ianuarie 2030, 09:00 (FAKE_NOW din conftest). Reminderul
pleacă cu 2 ore înainte (implicit), deci o rezervare de azi la 10:00 sau 11:00 îl
primește acum, iar una la 12:00 nu încă.

Serverul SMTP este înlocuit cu `FakeSMTP`, care păstrează mesajele în memorie;
un test folosește totuși `smtplib` real, spre un port închis, pentru eroarea de
conexiune.
"""

import smtplib
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.models import (
    Booking,
    BookingStatus,
    DeliveryStatus,
    Facility,
    Notification,
    NotificationCategory,
    NotificationDelivery,
    Payment,
    PaymentStatus,
)
from app.services import notification_worker
from app.services.booking_notices import BookingNotices
from app.services.notification_delivery_service import NotificationDeliveryService
from app.services.notification_senders import (
    ChannelSender,
    DeliveryError,
    SimulatedSender,
    SmtpSender,
    get_sender,
)
from tests.conftest import (
    ADMIN,
    ANDREI,
    DARIA,
    FAKE_NOW,
    TEREN,
    headers,
    make_booking,
    slot,
)

TODAY_10 = datetime(2030, 1, 7, 10)
TODAY_11 = datetime(2030, 1, 7, 11)
TODAY_12 = datetime(2030, 1, 7, 12)


# ---------- ajutoare ----------


class FakeSMTP:
    """Înlocuiește `smtplib.SMTP`: reține conexiunile și mesajele trimise.

    `fail` (o excepție) este ridicată la trimitere, ca să simulăm refuzurile
    serverului.
    """

    sent: list = []
    logins: list = []
    connections: list = []
    starttls_calls = 0
    fail: Exception | None = None

    def __init__(self, host, port, timeout=None, context=None):
        FakeSMTP.connections.append((host, port, timeout))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        FakeSMTP.starttls_calls += 1

    def login(self, user, password):
        FakeSMTP.logins.append((user, password))

    def send_message(self, message):
        if FakeSMTP.fail is not None:
            raise FakeSMTP.fail
        FakeSMTP.sent.append(message)

    def close(self):
        pass


@pytest.fixture
def smtp(monkeypatch):
    """Serverul SMTP fals, golit pentru fiecare test."""
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.connections = [], [], []
    FakeSMTP.starttls_calls, FakeSMTP.fail = 0, None
    monkeypatch.setattr("app.services.notification_senders.smtplib.SMTP", FakeSMTP)
    monkeypatch.setattr("app.services.notification_senders.smtplib.SMTP_SSL", FakeSMTP)
    return FakeSMTP


def smtp_settings(**overrides) -> Settings:
    """Setările aplicației cu trimiterea prin SMTP activată."""
    values = {"email_mode": "smtp", **overrides}
    return get_settings().model_copy(update=values)


def send_all(db, settings: Settings | None = None) -> int:
    """O rundă de livrare, cu e-mailul trimis prin `SmtpSender`."""
    sender = ChannelSender(
        email=SmtpSender(settings or smtp_settings()), others=SimulatedSender([])
    )
    return NotificationDeliveryService(db, sender=sender).process_due()


def notes(db, category: NotificationCategory) -> list[Notification]:
    db.expire_all()
    return list(
        db.scalars(
            select(Notification)
            .where(Notification.category == category)
            .order_by(Notification.id)
        )
    )


def deliveries(db) -> list[NotificationDelivery]:
    db.expire_all()
    return list(
        db.scalars(select(NotificationDelivery).order_by(NotificationDelivery.id))
    )


def book(client, user=ANDREI, day=8, hour=10):
    response = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, **slot(day, hour)},
        headers=headers(user),
    )
    assert response.status_code == 201, response.text
    return response.json()


def cancel(client, booking_id, user=ANDREI, reason=None):
    body = {"reason": reason} if reason else None
    return client.post(
        f"/v1/bookings/{booking_id}/cancel", json=body, headers=headers(user)
    )


def set_prices(db, full="40.00", reduced="15.00"):
    facility = db.get(Facility, TEREN)
    facility.full_price, facility.reduced_price = Decimal(full), Decimal(reduced)
    db.commit()


def remind(db) -> int:
    return BookingNotices(db).send_due_reminders()


# ---------- confirmarea ----------


def test_free_booking_sends_a_confirmation(client, db):
    booking = book(client)

    [note] = notes(db, NotificationCategory.BOOKING_CONFIRMATION)
    assert note.user_id == ANDREI
    assert note.booking_id == booking["id"]
    assert note.title == f"Rezervarea {booking['code']} este confirmată"
    assert "08.01.2030, 10:00–11:00" in note.body
    assert "Rezervarea este gratuită." in note.body
    assert "Poți anula gratuit până la 08.01.2030, 08:00." in note.body
    [delivery] = deliveries(db)
    assert delivery.channel == "email"
    assert delivery.status == DeliveryStatus.QUEUED
    assert delivery.reference == booking["code"]
    assert delivery.notification_id == note.id


def test_paid_booking_is_confirmed_by_the_receipt_not_at_creation(client, db):
    set_prices(db)
    booking = book(client)
    assert booking["status"] == "pending_payment"
    assert notes(db, NotificationCategory.BOOKING_CONFIRMATION) == []
    assert deliveries(db) == []

    response = client.post(
        f"/v1/payments/{booking['payment']['id']}/confirm",
        json={"paymentMethodToken": "tok_visa"},
        headers=headers(ANDREI),
    )
    assert response.status_code == 200
    # Plata reușită trimite chitanța pe e-mail: aceasta este confirmarea.
    assert len(notes(db, NotificationCategory.PAYMENT_RECEIPT)) == 1
    assert notes(db, NotificationCategory.BOOKING_CONFIRMATION) == []
    assert [d.channel for d in deliveries(db)] == ["email"]


def test_failed_booking_sends_nothing(client, db):
    make_booking(db, user_id=DARIA, start=datetime(2030, 1, 8, 10))
    response = client.post(
        "/v1/bookings",
        json={"facilityId": TEREN, **slot(8, 10)},
        headers=headers(ANDREI),
    )
    assert response.status_code == 409
    assert notes(db, NotificationCategory.BOOKING_CONFIRMATION) == []
    assert deliveries(db) == []


def test_waitlist_accept_sends_a_confirmation(client, db):
    taken = make_booking(db, user_id=ANDREI, start=datetime(2030, 1, 8, 10))
    joined = client.post(
        "/v1/waitlist",
        json={"facilityId": TEREN, **slot(8, 10)},
        headers=headers(DARIA),
    ).json()
    assert cancel(client, taken.id).status_code == 200
    accepted = client.post(
        f"/v1/waitlist/{joined['id']}/accept", headers=headers(DARIA)
    )
    assert accepted.status_code in (200, 201), accepted.text

    [note] = notes(db, NotificationCategory.BOOKING_CONFIRMATION)
    assert note.user_id == DARIA
    assert "este confirmată" in note.title


def test_waitlist_move_confirms_the_new_interval(client, db):
    mine = make_booking(db, user_id=DARIA, start=datetime(2030, 1, 8, 15))
    other = make_booking(db, user_id=ANDREI, start=datetime(2030, 1, 8, 10))
    joined = client.post(
        "/v1/waitlist",
        json={"facilityId": TEREN, **slot(8, 10), "replaceBookingId": mine.id},
        headers=headers(DARIA),
    ).json()
    assert cancel(client, other.id).status_code == 200
    accepted = client.post(
        f"/v1/waitlist/{joined['id']}/accept", headers=headers(DARIA)
    )
    assert accepted.status_code in (200, 201), accepted.text

    [note] = notes(db, NotificationCategory.BOOKING_CONFIRMATION)
    assert note.user_id == DARIA
    assert note.title.startswith("Rezervarea ta a fost mutată")
    assert "Intervalul vechi, 08.01.2030, 15:00–16:00, a fost eliberat." in note.body


# ---------- anularea ----------


def test_cancel_sends_a_cancellation(client, db):
    booking = book(client)
    response = cancel(client, booking["id"], reason="Am o restanță")
    assert response.status_code == 200

    [note] = notes(db, NotificationCategory.CANCELLATION)
    assert note.user_id == ANDREI
    assert note.title == f"Rezervarea {booking['code']} a fost anulată"
    assert "Motiv: Am o restanță." in note.body
    assert "Poți alege oricând alt interval din calendar." in note.body
    assert "rambursată" not in note.body
    references = [d.reference for d in deliveries(db)]
    assert references == [booking["code"], booking["code"]]  # confirmare + anulare


def test_cancel_of_a_paid_booking_mentions_the_refund(client, db):
    set_prices(db)
    booking = book(client)
    client.post(
        f"/v1/payments/{booking['payment']['id']}/confirm",
        json={"paymentMethodToken": "tok_visa"},
        headers=headers(ANDREI),
    )
    assert cancel(client, booking["id"]).status_code == 200

    [note] = notes(db, NotificationCategory.CANCELLATION)
    assert "Plata de 15,00 lei a fost rambursată integral" in note.body


def test_cancel_of_an_unpaid_booking_says_nothing_was_charged(client, db):
    set_prices(db)
    booking = book(client)
    assert cancel(client, booking["id"]).status_code == 200

    [note] = notes(db, NotificationCategory.CANCELLATION)
    assert "Plata nu fusese efectuată, deci nu ți s-a încasat nimic." in note.body


def test_cancel_by_admin_from_the_user_endpoint(client, db):
    booking = book(client)
    assert cancel(client, booking["id"], user=ADMIN).status_code == 200

    [note] = notes(db, NotificationCategory.CANCELLATION)
    assert note.user_id == ANDREI
    assert note.title.endswith("a fost anulată de administrator")


def test_admin_cancel_also_goes_by_email(client, db):
    booking = make_booking(db, user_id=ANDREI, start=datetime(2030, 1, 8, 10))
    response = client.post(
        f"/v1/admin/bookings/{booking.id}/cancel",
        json={"reason": "Lucrări la instalația electrică"},
        headers=headers(ADMIN),
    )
    assert response.status_code == 200

    [note] = notes(db, NotificationCategory.CANCELLATION)
    [delivery] = deliveries(db)
    assert delivery.notification_id == note.id
    assert delivery.channel == "email"


# ---------- reminderul ----------


def test_reminder_for_a_booking_starting_soon(db):
    booking = make_booking(db, user_id=ANDREI, start=TODAY_10)

    assert remind(db) == 1
    [note] = notes(db, NotificationCategory.REMINDER)
    assert note.user_id == ANDREI
    assert note.booking_id == booking.id
    assert note.title.startswith("Reminder: ") and note.title.endswith(" la 10:00")
    assert "07.01.2030, 10:00–11:00" in note.body
    [delivery] = deliveries(db)
    assert delivery.channel == "email"
    db.expire_all()
    assert db.get(Booking, booking.id).reminder_sent_at == FAKE_NOW


def test_reminder_is_sent_only_once(db):
    make_booking(db, user_id=ANDREI, start=TODAY_10)
    assert remind(db) == 1
    assert remind(db) == 0
    assert len(notes(db, NotificationCategory.REMINDER)) == 1


def test_reminder_window_is_two_hours(db):
    make_booking(db, user_id=ANDREI, start=TODAY_11)  # exact 2 ore: da
    make_booking(db, user_id=DARIA, start=TODAY_12)  # 3 ore: încă nu
    assert remind(db) == 1
    [note] = notes(db, NotificationCategory.REMINDER)
    assert note.user_id == ANDREI


def test_no_reminder_for_started_cancelled_or_released_bookings(db):
    make_booking(db, user_id=ANDREI, start=datetime(2030, 1, 7, 9))  # a început
    make_booking(db, user_id=DARIA, start=TODAY_10, status=BookingStatus.CANCELLED)
    released = make_booking(db, user_id=ANDREI, facility_id=2, start=TODAY_10)
    released.early_released_at = FAKE_NOW
    db.commit()
    assert remind(db) == 0


def test_no_reminder_for_a_booking_made_inside_the_window(db):
    booking = make_booking(db, user_id=ANDREI, start=TODAY_10)
    # făcută la 08:30, deci după 08:00 (10:00 minus 2 ore): are deja confirmarea
    booking.created_at = datetime(2030, 1, 7, 8, 30)
    db.commit()
    assert remind(db) == 0


def test_no_reminder_while_payment_is_pending(db):
    booking = make_booking(db, user_id=ANDREI, start=TODAY_10)
    db.add(
        Payment(
            booking_id=booking.id,
            user_id=ANDREI,
            amount=Decimal("15.00"),
            price_tier="reduced",
            status=PaymentStatus.PENDING,
            attempts=0,
            expires_at=FAKE_NOW + timedelta(minutes=15),
        )
    )
    db.commit()
    assert remind(db) == 0


def test_reschedule_resets_the_reminder(client, db):
    booking = make_booking(db, user_id=ANDREI, start=datetime(2030, 1, 8, 10))
    booking.reminder_sent_at = FAKE_NOW
    db.commit()
    response = client.patch(
        f"/v1/bookings/{booking.id}", json=slot(8, 15), headers=headers(ANDREI)
    )
    assert response.status_code == 200
    db.expire_all()
    assert db.get(Booking, booking.id).reminder_sent_at is None


def test_worker_round_sends_reminders(db, monkeypatch, smtp):
    make_booking(db, user_id=ANDREI, start=TODAY_10)
    monkeypatch.setattr(
        "app.services.notification_worker.NotificationDeliveryService",
        lambda session: NotificationDeliveryService(
            session,
            sender=ChannelSender(SmtpSender(smtp_settings()), SimulatedSender([])),
        ),
    )
    assert notification_worker.run_once() == 1
    [message] = smtp.sent
    assert message["To"] == "Andrei Munteanu <andrei.munteanu@student.usv.ro>"
    assert message["Subject"].startswith("USV Sport · Reminder: ")


# ---------- trimiterea prin SMTP ----------


def test_email_content(client, db, smtp):
    booking = book(client)
    assert send_all(db) == 1

    [message] = smtp.sent
    assert message["From"] == "USV Sport <no-reply@usv-sport.local>"
    assert message["To"] == "Andrei Munteanu <andrei.munteanu@student.usv.ro>"
    assert (
        message["Subject"]
        == f"USV Sport · Rezervarea {booking['code']} este confirmată"
    )
    assert message["Auto-Submitted"] == "auto-generated"
    text = message.get_body(preferencelist=("plain",)).get_content()
    html = message.get_body(preferencelist=("html",)).get_content()
    assert text.startswith("Bună, Andrei,")
    assert "08.01.2030, 10:00–11:00" in text
    assert "http://localhost:5173/programari" in text
    assert "Rezervare confirmată" in html
    assert 'href="http://localhost:5173/programari"' in html
    [delivery] = deliveries(db)
    assert delivery.status == DeliveryStatus.SENT
    assert delivery.attempts == 1
    assert smtp.connections == [("localhost", 1025, 10)]
    assert smtp.logins == []  # Mailpit: fără cont


def test_email_html_is_escaped_and_subject_is_one_line(client, db, smtp):
    booking = book(client)
    cancel(client, booking["id"], reason="<script>alert(1)</script>")
    note = notes(db, NotificationCategory.CANCELLATION)[0]
    note.title = "Titlu\r\nBcc: atacator@example.com"
    db.commit()
    send_all(db)

    message = smtp.sent[-1]
    assert message["Bcc"] is None
    assert "\n" not in message["Subject"]
    html = message.get_body(preferencelist=("html",)).get_content()
    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_login_and_starttls_when_configured(client, db, smtp):
    book(client)
    settings = smtp_settings(
        smtp_security="starttls",
        smtp_port=587,
        smtp_username="cont@example.com",
        smtp_password=SecretStr("parola-secreta"),
    )
    assert send_all(db, settings) == 1
    assert smtp.starttls_calls == 1
    assert smtp.logins == [("cont@example.com", "parola-secreta")]
    assert len(smtp.sent) == 1


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            smtplib.SMTPAuthenticationError(535, b"bad credentials for secret-host"),
            "Serverul de e-mail a refuzat autentificarea (verifică contul SMTP).",
        ),
        (
            smtplib.SMTPRecipientsRefused({"x@y.ro": (550, b"no such user")}),
            "Serverul de e-mail a refuzat adresa destinatarului.",
        ),
        (
            smtplib.SMTPDataError(554, b"internal relay mx1.secret"),
            "Serverul de e-mail a respins mesajul (cod 554).",
        ),
        (TimeoutError("timed out"), "Serverul de e-mail nu a putut fi contactat."),
    ],
)
def test_smtp_errors_go_to_the_retry_queue(client, db, smtp, error, expected):
    book(client)
    smtp.fail = error
    send_all(db)

    [delivery] = deliveries(db)
    assert delivery.status == DeliveryStatus.RETRYING
    assert delivery.last_error == expected
    assert "secret" not in delivery.last_error
    assert delivery.next_attempt_at == FAKE_NOW + timedelta(minutes=1)


def test_unreachable_server_with_real_smtplib(client, db):
    book(client)
    # Portul 1 de pe localhost nu are niciun server: conexiunea este refuzată.
    send_all(db, smtp_settings(smtp_port=1, smtp_timeout_seconds=2))
    [delivery] = deliveries(db)
    assert delivery.status == DeliveryStatus.RETRYING
    assert delivery.last_error == "Serverul de e-mail nu a putut fi contactat."


def test_user_without_email_address(client, db, smtp):
    book(client)
    delivery = deliveries(db)[0]
    delivery.notification.user.email = "  "  # doar în sesiune, fără commit
    with pytest.raises(DeliveryError, match="nu are o adresă de e-mail"):
        SmtpSender(smtp_settings()).send(delivery)
    db.rollback()
    assert smtp.sent == []


def test_sender_follows_the_configuration(monkeypatch):
    monkeypatch.setattr(
        "app.services.notification_senders.get_settings",
        lambda: smtp_settings(),
    )
    sender = get_sender()
    assert isinstance(sender, ChannelSender)
    assert isinstance(sender.email, SmtpSender)
    assert isinstance(sender.others, SimulatedSender)

    monkeypatch.setattr(
        "app.services.notification_senders.get_settings",
        lambda: smtp_settings(email_mode="simulated"),
    )
    assert isinstance(get_sender(), SimulatedSender)


def test_sms_and_push_stay_simulated_in_smtp_mode(db, smtp):
    note = Notification(
        user_id=ANDREI,
        category=NotificationCategory.MAINTENANCE,
        title="Test",
        body="Test",
    )
    db.add(note)
    NotificationDeliveryService(db).enqueue(note, ["sms", "push", "email"], "INC-1")
    db.commit()
    assert send_all(db) == 3
    assert len(smtp.sent) == 1
    assert {d.status for d in deliveries(db)} == {DeliveryStatus.SENT}


def test_default_mode_is_simulated(monkeypatch):
    monkeypatch.delenv("EMAIL_MODE", raising=False)
    settings = Settings(
        _env_file=None, database_url="postgresql+psycopg://x/y", jwt_secret="x" * 40
    )
    assert settings.email_mode == "simulated"
