"""KAN-92: loguri structurate, identificatorul cererii și monitorizarea erorilor.

Logurile sunt citite printr-un handler de test cu același format JSON ca în
aplicație; Sentry primește un „transport” de test care păstrează evenimentele
în memorie (nimic nu pleacă în rețea).
"""

import io
import json
import logging
import re

import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from app.core import monitoring
from app.core.logs import JsonFormatter, TextFormatter, scrub
from app.services.user_service import UserService
from tests.conftest import ANDREI, headers

HEX_ID = re.compile(r"^[0-9a-f]{32}$")
SECRET_TEXT = "ana.pop@student.usv.ro Bearer abc.def.ghi password=Secret123"


@pytest.fixture
def log_lines():
    """Rândurile de log (JSON, ca în aplicație) scrise în timpul testului."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    previous = root.level
    root.setLevel(logging.INFO)

    def read() -> list[dict]:
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    yield read
    root.removeHandler(handler)
    root.setLevel(previous)


@pytest.fixture
def broken_profile(monkeypatch):
    """`GET /users/me` aruncă o eroare neprevăzută, cu date sensibile în mesaj."""

    def boom(_user):
        raise RuntimeError(SECRET_TEXT)

    monkeypatch.setattr(UserService, "present", staticmethod(boom))


class MemoryTransport(Transport):
    """Transportul de test pentru Sentry: păstrează evenimentele în listă."""

    def __init__(self, options=None):
        super().__init__(options)
        self.events: list[dict] = []

    def capture_envelope(self, envelope):
        event = envelope.get_event()
        if event is not None:
            self.events.append(event)


@pytest.fixture
def sentry_events():
    """Sentry pornit cu transportul de test; oprit la final."""
    transport = MemoryTransport()
    monitoring.init_monitoring(
        "https://cheie@o0.ingest.sentry.io/0", "test", "0.1.0", transport=transport
    )
    yield transport.events
    sentry_sdk.get_client().close()
    monitoring.init_monitoring(None, "test", "0.1.0")


def request_logs(lines: list[dict]) -> list[dict]:
    return [line for line in lines if line.get("message") == "request"]


# ---------- identificatorul cererii ----------


def test_every_response_has_a_request_id(client):
    response = client.get("/v1/health")
    assert HEX_ID.fullmatch(response.headers["X-Request-ID"])


def test_a_valid_incoming_request_id_is_kept(client):
    response = client.get("/v1/health", headers={"X-Request-ID": "proxy-1234.abc"})
    assert response.headers["X-Request-ID"] == "proxy-1234.abc"


@pytest.mark.parametrize(
    "incoming", ["scurt", "are spatii in el", "x" * 65, "linie\tnoua1234"]
)
def test_an_invalid_incoming_request_id_is_replaced(client, incoming):
    response = client.get("/v1/health", headers={"X-Request-ID": incoming})
    assert HEX_ID.fullmatch(response.headers["X-Request-ID"])


def test_the_frontend_can_read_the_request_id(client):
    response = client.get("/v1/health", headers={"Origin": "http://localhost:5173"})
    assert "x-request-id" in response.headers["access-control-expose-headers"].lower()


# ---------- logul fiecărei cereri ----------


def test_each_request_is_logged_as_json_with_user_and_without_query(client, log_lines):
    response = client.get(
        "/v1/users/me?cauta=ana.pop@student.usv.ro", headers=headers(ANDREI)
    )
    assert response.status_code == 200

    [entry] = request_logs(log_lines())
    assert entry["level"] == "INFO"
    assert entry["method"] == "GET"
    assert entry["path"] == "/v1/users/me"  # fără query string
    assert entry["status"] == 200
    assert entry["durationMs"] >= 0
    assert entry["requestId"] == response.headers["X-Request-ID"]
    assert (entry["userId"], entry["userRole"]) == (ANDREI, "student")
    assert entry["timestamp"].endswith("Z")
    text = json.dumps(entry)
    assert "usv.ro" not in text and "Bearer" not in text


def test_anonymous_requests_are_logged_without_user(client, log_lines):
    client.get("/v1/health")
    [entry] = request_logs(log_lines())
    assert entry["userId"] is None and entry["status"] == 200


def test_rejected_requests_are_logged_with_their_status(client, log_lines):
    client.get("/v1/users/me")  # fără token
    [entry] = request_logs(log_lines())
    assert entry["status"] == 401


# ---------- erori neprevăzute (500) ----------


def test_an_unexpected_error_becomes_a_problem_500_without_details(
    client, broken_profile
):
    response = client.get("/v1/users/me", headers=headers(ANDREI))
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert body["extensions"]["requestId"] == response.headers["X-Request-ID"]
    assert "Secret123" not in response.text and "usv.ro" not in response.text


def test_an_unexpected_error_is_logged_with_request_user_and_scrubbed_stack(
    client, broken_profile, log_lines
):
    response = client.get("/v1/users/me", headers=headers(ANDREI))
    lines = log_lines()

    [error] = [line for line in lines if line["level"] == "ERROR"]
    assert error["requestId"] == response.headers["X-Request-ID"]
    assert error["userId"] == ANDREI
    assert error["error"]["type"] == "RuntimeError"
    assert "boom" in error["error"]["stack"]  # funcția în care a apărut eroarea
    text = json.dumps(error)
    for secret in ("ana.pop", "abc.def.ghi", "Secret123"):
        assert secret not in text
    [entry] = request_logs(lines)
    assert entry["status"] == 500


def test_an_unexpected_error_is_sent_to_monitoring_without_sensitive_data(
    client, broken_profile, sentry_events
):
    response = client.get(
        "/v1/users/me?cauta=ceva", headers={**headers(ANDREI), "Cookie": "sesiune=1"}
    )
    sentry_sdk.flush()

    [event] = sentry_events
    assert event["tags"]["request_id"] == response.headers["X-Request-ID"]
    assert event["tags"]["http.path"] == "/v1/users/me"
    assert event["tags"]["user.role"] == "student"
    assert event["user"] == {"id": str(ANDREI)}
    [exception] = event["exception"]["values"]
    assert exception["type"] == "RuntimeError"
    assert "Secret123" not in exception["value"]
    assert all("vars" not in frame for frame in exception["stacktrace"]["frames"])
    assert "request" not in event and "breadcrumbs" not in event
    text = json.dumps(event)
    for secret in ("ana.pop", "abc.def.ghi", "sesiune", "cauta", "eyJ"):
        assert secret not in text


def test_business_errors_are_not_sent_to_monitoring(client, sentry_events):
    client.get("/v1/users/me")  # 401: comportament normal, nu bug
    client.get("/v1/bookings/999999", headers=headers(ANDREI))  # 404
    sentry_sdk.flush()
    assert sentry_events == []


def test_monitoring_is_off_without_dsn():
    assert monitoring.init_monitoring(None, "test", "0.1.0") is False
    assert monitoring.init_monitoring("", "test", "0.1.0") is False


# ---------- ascunderea datelor sensibile ----------


@pytest.mark.parametrize(
    ("text", "hidden"),
    [
        (
            "(psycopg.errors.UniqueViolation) duplicate key\n"
            "DETAIL:  Key (email)=(ana@usv.ro) already exists.\n"
            "[SQL: INSERT INTO users (email) VALUES (%(email)s)]\n"
            "[parameters: {'email': 'ana@usv.ro', 'first_name': 'Ana'}]\n"
            "(Background on this error at: https://sqlalche.me/e/20/gkpj)",
            ["ana@usv.ro", "'Ana'"],
        ),
        ("Authorization: Bearer abc.DEF-123", ["abc.DEF-123"]),
        ("token eyJhbGciOi.eyJzdWIiOiIxIn0.c2lnbmF0dXJl", ["eyJhbGciOi"]),
        ("password=parola123 secret: s3cr3t", ["parola123", "s3cr3t"]),
        ("trimis la elena.ionescu@usv.ro", ["elena.ionescu"]),
    ],
)
def test_scrub_hides_sensitive_values(text, hidden):
    clean = scrub(text)
    for value in hidden:
        assert value not in clean


def test_scrub_keeps_the_useful_parts():
    clean = scrub("[SQL: SELECT 1]\n[parameters: {'x': 1}]\n(Background on ...)")
    assert "[SQL: SELECT 1]" in clean and "(Background on ...)" in clean
    assert "[parameters: ascunși]" in clean


def test_text_format_has_the_same_fields():
    record = logging.LogRecord(
        "app.request", logging.INFO, __file__, 1, "request", None, None
    )
    record.status = 200
    line = TextFormatter().format(record)
    assert "INFO" in line and "app.request: request" in line and "status=200" in line
