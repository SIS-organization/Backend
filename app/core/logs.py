"""Loguri structurate (KAN-92).

Fiecare rând de log este un obiect JSON (`LOG_FORMAT=json`, implicit) sau un rând
de text lizibil (`LOG_FORMAT=text`, comod la dezvoltare). Rândurile scrise în
timpul unei cereri au automat `requestId`, `userId` și `userRole`.

Date sensibile: logurile NU conțin antete, corpul cererilor, query string-uri,
adrese IP sau e-mailuri. Textele de eroare trec prin `scrub`, care ascunde
e-mailurile, token-urile (JWT, Bearer), parolele și parametrii SQL pe care
SQLAlchemy îi pune în mesajele de eroare.
"""

import json
import logging
import re
import sys
from datetime import datetime, timezone

from app.core import request_context

# Ce se ascunde din orice text de eroare (mesaje și stack trace).
_SCRUB_RULES: list[tuple[re.Pattern[str], str]] = [
    # SQLAlchemy: „[parameters: {...}]” conține valorile din cerere (e-mail, nume).
    (re.compile(r"\[parameters: [^\n]*"), "[parameters: ascunși]"),
    # PostgreSQL: „DETAIL:  Key (email)=(ana@usv.ro) already exists.”
    (re.compile(r"(Key \([^)]*\)=)\([^)]*\)"), r"\1(ascuns)"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [ascuns]"),
    (re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"), "[jwt ascuns]"),
    (
        re.compile(r"(?i)\b(password|parola|secret|token|api_key)(\s*[=:]\s*)\S+"),
        r"\1\2[ascuns]",
    ),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[email ascuns]"),
]

# Atributele standard ale unui LogRecord (restul sunt câmpuri `extra=`).
_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "color_message",  # uvicorn: același mesaj, cu coduri de culoare pentru terminal
}


def scrub(text: str) -> str:
    """Textul fără date sensibile (vezi regulile de mai sus)."""
    for pattern, replacement in _SCRUB_RULES:
        text = pattern.sub(replacement, text)
    return text


def _context_fields() -> dict:
    """requestId / userId / userRole ale cererii curente (dacă există una)."""
    context = request_context.current()
    if context is None:
        return {}
    return {
        "requestId": context.request_id,
        "userId": context.user_id,
        "userRole": context.user_role,
    }


def _extra_fields(record: logging.LogRecord) -> dict:
    """Câmpurile date cu `logger.info(..., extra={...})`."""
    return {
        key: value
        for key, value in record.__dict__.items()
        if key not in _STANDARD_ATTRS and not key.startswith("_")
    }


class JsonFormatter(logging.Formatter):
    """Un obiect JSON pe rând, ușor de căutat și de filtrat."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub(record.getMessage()),
        }
        entry.update(_context_fields())
        entry.update(_extra_fields(record))
        if record.exc_info:
            exc_type, exc_value, _ = record.exc_info
            entry["error"] = {
                "type": exc_type.__name__ if exc_type else None,
                "message": scrub(str(exc_value)),
                "stack": scrub(self.formatException(record.exc_info)),
            }
        return json.dumps(entry, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """Rând de text pentru dezvoltare, cu același conținut (și tot curățat)."""

    def format(self, record: logging.LogRecord) -> str:
        fields = {**_context_fields(), **_extra_fields(record)}
        details = " ".join(f"{k}={v}" for k, v in fields.items() if v is not None)
        time_text = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        line = f"{time_text} {record.levelname:<7} {record.name}: "
        line += scrub(record.getMessage())
        if details:
            line += f" [{details}]"
        if record.exc_info:
            line += "\n" + scrub(self.formatException(record.exc_info))
        return line


def configure_logging(level: str = "INFO", fmt: str = "json") -> None:
    """Toate logurile (aplicația și uvicorn) merg pe stderr, în formatul ales.

    Logul de acces al uvicorn este oprit: îl înlocuiește rândul „request” scris
    de middleware, care are requestId și utilizatorul, dar nu are query string.
    """
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter() if fmt == "json" else TextFormatter())

    root = logging.getLogger()
    # Păstrăm doar handler-ele altora (ex. cele ale pytest), nu și pe ale noastre vechi.
    root.handlers = [h for h in root.handlers if not getattr(h, "_usv", False)]
    handler._usv = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(level)

    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    access = logging.getLogger("uvicorn.access")
    access.handlers = []
    access.propagate = False
    access.disabled = True
