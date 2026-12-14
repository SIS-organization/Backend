"""Monitorizarea erorilor cu Sentry (KAN-92).

Pornită doar dacă `SENTRY_DSN` este setat în .env (adresa proiectului din
sentry.io; contul gratuit ajunge). Fără DSN, erorile apar doar în loguri.

Ce primește Sentry pentru o eroare 500: tipul și mesajul erorii, stack trace-ul
(fără valorile variabilelor), metoda și calea cererii, `requestId` (același ca
în loguri și în antetul `X-Request-ID` al răspunsului) și utilizatorul afectat
DOAR prin id și rol. NU primește antete, cookie-uri, corpul cererii, query
string, adresa IP, e-mailul sau numele. Evenimentul este reconstruit dintr-o
listă de câmpuri permise (`_allowed_event`), deci nimic altceva nu ajunge acolo.
"""

import sentry_sdk
from sentry_sdk.transport import Transport

from app.core.logs import scrub
from app.core.request_context import RequestContext

# Câmpurile unui eveniment Sentry care pot pleca (restul se șterg).
_EVENT_KEYS = {
    "event_id",
    "timestamp",
    "level",
    "platform",
    "environment",
    "release",
    "exception",
    "tags",
    "user",
    "sdk",
}
_FRAME_KEYS = {"filename", "function", "lineno", "module", "in_app", "abs_path"}

_enabled = False


def init_monitoring(
    dsn: str | None,
    environment: str,
    release: str,
    transport: Transport | None = None,
) -> bool:
    """Pornește Sentry, dacă există DSN. Întoarce True dacă e pornit.

    `transport` este folosit doar de teste (prinde evenimentele fără rețea).
    """
    global _enabled
    if not dsn:
        _enabled = False
        return False
    options: dict = {
        "dsn": dsn,
        "environment": environment,
        "release": release,
        # Fără integrări automate: trimitem doar erorile 500, explicit, din
        # middleware, cu câmpurile alese de noi (fără loguri, fără cereri HTTP).
        "default_integrations": False,
        "auto_enabling_integrations": False,
        "traces_sample_rate": 0.0,
        "before_send": _allowed_event,
    }
    if transport is not None:
        options["transport"] = transport
    sentry_sdk.init(**options)
    _enabled = True
    return True


def report_exception(exc: BaseException, context: RequestContext | None) -> None:
    """Trimite eroarea în Sentry (dacă e pornit), cu cererea și utilizatorul."""
    if not _enabled:
        return
    with sentry_sdk.new_scope() as scope:
        if context is not None:
            scope.set_tag("request_id", context.request_id)
            scope.set_tag("http.method", context.method)
            scope.set_tag("http.path", context.path)
            if context.user_id is not None:
                scope.set_user({"id": str(context.user_id)})
                scope.set_tag("user.role", context.user_role or "")
        scope.capture_exception(exc)


def _allowed_event(event: dict, _hint: dict) -> dict:
    """Evenimentul doar cu câmpurile permise; mesajele trec prin `scrub`."""
    clean = {key: value for key, value in event.items() if key in _EVENT_KEYS}
    user = event.get("user") or {}
    clean["user"] = {"id": user["id"]} if "id" in user else {}
    values = (event.get("exception") or {}).get("values", [])
    clean["exception"] = {"values": [_allowed_exception(item) for item in values]}
    return clean


def _allowed_exception(item: dict) -> dict:
    """O eroare din eveniment: tipul, mesajul curățat și stack trace-ul fără
    valorile variabilelor locale."""
    value = item.get("value")
    frames = (item.get("stacktrace") or {}).get("frames", [])
    return {
        "type": item.get("type"),
        "value": scrub(value) if isinstance(value, str) else value,
        "stacktrace": {
            "frames": [
                {k: v for k, v in frame.items() if k in _FRAME_KEYS} for frame in frames
            ]
        },
    }
