"""KAN-113: raportul lunar trimis pe e-mail administratorilor.

Ceasul serviciului este mutat pe 1 februarie 2030, 08:00, deci se trimite
raportul lunii ianuarie 2030. Seed-ul are un singur administrator (ADMIN).
Trimiterea e-mailurilor este înlocuită cu o listă (nimic nu pleacă în rețea).
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.models import AccessStatus, DeliveryStatus, MonthlyReportEmail, User
from app.services import monthly_report_service, notification_worker
from app.services.monthly_report_service import MonthlyReportService
from app.services.notification_senders import DeliveryError
from tests.conftest import ADMIN, ANDREI, TEREN, headers, make_booking

FIRST = datetime(2030, 2, 1, 8, 0)
URL = "/v1/admin/reports/monthly"


@pytest.fixture
def clock(monkeypatch):
    """Ceasul serviciului: implicit 1 februarie 2030, 08:00; se poate muta."""
    state = {"now": FIRST}
    monkeypatch.setattr(monthly_report_service, "now_local", lambda: state["now"])
    return state


@pytest.fixture
def outbox(monkeypatch):
    """E-mailurile „trimise”; `fail` = câte trimiteri să eșueze întâi."""
    box = {"messages": [], "fail": 0}

    def fake_send(message):
        if box["fail"]:
            box["fail"] -= 1
            raise DeliveryError("Serverul de e-mail nu a putut fi contactat.")
        box["messages"].append(message)
        return True

    monkeypatch.setattr(monthly_report_service, "send_email", fake_send)
    return box


def rows(db) -> list[MonthlyReportEmail]:
    db.expire_all()
    return db.scalars(select(MonthlyReportEmail).order_by(MonthlyReportEmail.id)).all()


def run(db) -> int:
    return MonthlyReportService(db).send_due()


# ---------- trimiterea programată ----------


def test_on_the_first_day_every_admin_gets_last_months_report(db, clock, outbox):
    make_booking(db, ANDREI, TEREN, datetime(2030, 1, 14, 18))
    assert run(db) == 1
    [item] = rows(db)
    assert (item.admin_user_id, f"{item.period_start:%Y-%m}") == (ADMIN, "2030-01")
    assert (item.status, item.attempts, item.sent_at) == (DeliveryStatus.SENT, 1, FIRST)

    [message] = outbox["messages"]
    assert message["To"] == "Administrator Baza Sportiva <admin@usm.ro>"
    assert message["Subject"] == "USV Sport · Raportul de activitate – ianuarie 2030"
    [attachment] = list(message.iter_attachments())
    assert attachment.get_filename() == "raport-activitate-2030-01.pdf"
    assert attachment.get_content_type() == "application/pdf"
    assert attachment.get_content().startswith(b"%PDF")
    text = message.get_body(("plain",)).get_content()
    assert "Rezervări înregistrate: 1" in text
    assert "/admin/rapoarte" in text


def test_no_choice_is_needed_the_report_is_always_sent(db, clock, outbox):
    """Preferințele administratorului (ex. raportul zilnic oprit) nu contează."""
    run(db)
    assert len(outbox["messages"]) == 1


def test_the_report_is_sent_only_once_per_month(db, clock, outbox):
    run(db)
    clock["now"] = FIRST + timedelta(hours=5)
    assert run(db) == 0
    clock["now"] = FIRST + timedelta(days=1)
    run(db)
    assert len(outbox["messages"]) == 1 and len(rows(db)) == 1


def test_catch_up_in_the_first_days_but_not_later(db, clock, outbox):
    clock["now"] = datetime(2030, 2, 3, 12)  # aplicația a fost oprită pe 1 și 2
    run(db)
    assert len(outbox["messages"]) == 1
    clock["now"] = datetime(2030, 3, 4, 9)  # prea târziu pentru februarie
    run(db)
    assert len(outbox["messages"]) == 1
    assert [f"{r.period_start:%Y-%m}" for r in rows(db)] == ["2030-01"]


def test_january_report_comes_in_january_for_december(db, clock, outbox):
    clock["now"] = datetime(2031, 1, 1, 0, 5)
    run(db)
    assert f"{rows(db)[0].period_start:%Y-%m-%d}" == "2030-12-01"
    assert "decembrie 2030" in outbox["messages"][0]["Subject"]


def test_nothing_happens_on_other_days(db, outbox):
    """FAKE_NOW din conftest este 7 ianuarie: nu este începutul lunii."""
    assert run(db) == 0
    assert rows(db) == [] and outbox["messages"] == []


def test_failed_sends_are_retried_then_marked_failed(db, clock, outbox):
    outbox["fail"] = 1
    run(db)
    [item] = rows(db)
    assert (item.status, item.attempts) == (DeliveryStatus.RETRYING, 1)
    assert item.next_attempt_at == FIRST + timedelta(minutes=1)
    assert item.last_error == "Serverul de e-mail nu a putut fi contactat."

    clock["now"] = FIRST + timedelta(seconds=30)  # încă nu
    assert run(db) == 0
    clock["now"] = FIRST + timedelta(minutes=1)
    run(db)
    [item] = rows(db)
    assert (item.status, item.attempts, item.last_error) == (
        DeliveryStatus.SENT,
        2,
        None,
    )


def test_after_the_maximum_attempts_the_send_fails(db, clock, outbox):
    outbox["fail"] = 100
    for _ in range(5):  # NOTIFICATION_MAX_ATTEMPTS implicit
        run(db)
        clock["now"] += timedelta(hours=2)
    [item] = rows(db)
    assert (item.status, item.attempts, item.next_attempt_at) == (
        DeliveryStatus.FAILED,
        5,
        None,
    )
    assert outbox["messages"] == []


def test_suspended_admins_get_nothing(db, clock, outbox):
    db.get(User, ADMIN).access_status = AccessStatus.SUSPENDED
    db.commit()
    run(db)
    assert rows(db) == [] and outbox["messages"] == []


def test_an_admin_suspended_before_sending_is_skipped(db, clock, outbox):
    outbox["fail"] = 1
    run(db)  # în coadă, cu o reîncercare
    db.get(User, ADMIN).access_status = AccessStatus.SUSPENDED
    db.commit()
    clock["now"] = FIRST + timedelta(minutes=5)
    run(db)
    [item] = rows(db)
    assert item.status == DeliveryStatus.FAILED
    assert outbox["messages"] == []


def test_the_background_worker_sends_the_report(db, clock, outbox):
    notification_worker.run_once()
    assert len(outbox["messages"]) == 1


def test_simulated_emails_count_as_sent(db, clock):
    """Fără SMTP (EMAIL_MODE=simulated în teste), trimiterea reușește simulat."""
    run(db)
    assert rows(db)[0].status == DeliveryStatus.SENT


# ---------- endpoint-urile ----------


def test_send_now_goes_only_to_the_current_admin(client, db, outbox):
    response = client.post(f"{URL}/send-now?month=2029-12", headers=headers(ADMIN))
    assert response.status_code == 200, response.text
    assert response.json() == {
        "month": "2029-12",
        "sentTo": "admin@usm.ro",
        "delivered": True,
    }
    assert "decembrie 2029" in outbox["messages"][0]["Subject"]
    assert rows(db) == []  # trimiterile programate nu se schimbă


def test_send_now_defaults_to_last_month_and_reports_errors(client, outbox):
    data = client.post(f"{URL}/send-now", headers=headers(ADMIN)).json()
    assert data["month"] == "2029-12"  # „acum” = 7 ianuarie 2030
    outbox["fail"] = 1
    response = client.post(f"{URL}/send-now", headers=headers(ADMIN))
    assert response.status_code == 503
    assert response.json()["code"] == "EMAIL_NOT_SENT"


def test_send_now_in_simulated_mode(client):
    data = client.post(f"{URL}/send-now", headers=headers(ADMIN)).json()
    assert data["delivered"] is False


@pytest.mark.parametrize("month", ["2030-13", "2030-1", "ianuarie"])
def test_send_now_month_format(client, month):
    response = client.post(f"{URL}/send-now?month={month}", headers=headers(ADMIN))
    assert response.status_code == 400


def test_history_shows_each_send(client, db, clock, outbox):
    outbox["fail"] = 1
    run(db)
    [entry] = client.get(URL, headers=headers(ADMIN)).json()
    assert entry["month"] == "2030-01"
    assert (entry["status"], entry["attempts"]) == ("retrying", 1)
    assert entry["adminName"] == "Administrator Baza Sportiva"
    assert entry["sentAt"] is None


def test_only_administrators(client):
    assert client.get(URL, headers=headers(ANDREI)).status_code == 403
    assert client.post(f"{URL}/send-now", headers=headers(ANDREI)).status_code == 403
    assert client.post(f"{URL}/send-now").status_code == 401


def test_with_smtp_the_report_goes_through_the_mail_server(db, clock, monkeypatch):
    """Cu EMAIL_MODE=smtp, raportul pleacă prin serverul SMTP (aici: unul fals)."""
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            self.address = (host, port)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def send_message(self, message):
            sent.append(message)

    settings = get_settings().model_copy(update={"email_mode": "smtp"})
    monkeypatch.setattr(
        "app.services.notification_senders.get_settings", lambda: settings
    )
    monkeypatch.setattr("app.services.notification_senders.smtplib.SMTP", FakeSMTP)
    run(db)
    [message] = sent
    assert message["To"].endswith("<admin@usm.ro>")
    assert rows(db)[0].status == DeliveryStatus.SENT
