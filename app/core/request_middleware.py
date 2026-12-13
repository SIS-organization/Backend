"""Middleware pentru loguri și monitorizare (KAN-92).

Pentru fiecare cerere HTTP:
  * îi dă un identificator (`X-Request-ID`): îl păstrează pe cel trimis de client
    (sau de un proxy) dacă are formă validă, altfel generează unul nou; el apare
    în antetul răspunsului, în toate logurile cererii și în Sentry, deci o eroare
    raportată de un utilizator se găsește după acest id;
  * scrie la final un rând de log „request” (metodă, cale fără query string,
    status, durată, utilizator);
  * o eroare neprevăzută (bug) este scrisă în log cu stack trace-ul, trimisă în
    monitorizare și transformată în răspunsul RFC 7807 `500 INTERNAL_ERROR`, cu
    `requestId`, fără detalii interne.

Middleware ASGI simplu (nu BaseHTTPMiddleware), ca să nu schimbe felul în care
rulează endpoint-urile.
"""

import logging
import re
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core import request_context
from app.core.monitoring import report_exception
from app.core.request_context import RequestContext

REQUEST_ID_HEADER = "X-Request-ID"
# Un id venit din afară este acceptat doar cu această formă (fără spații sau
# caractere care ar putea strica logurile).
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

logger = logging.getLogger("app.request")


def _request_id(scope: Scope) -> str:
    """Id-ul primit în antet (dacă e valid) sau unul nou."""
    incoming = Headers(scope=scope).get(REQUEST_ID_HEADER)
    if incoming and _VALID_REQUEST_ID.fullmatch(incoming):
        return incoming
    return uuid.uuid4().hex


def _internal_error(context: RequestContext) -> JSONResponse:
    """Răspunsul pentru o eroare neprevăzută: fără detalii interne, doar id-ul
    cererii (utilizatorul îl poate da echipei, care găsește eroarea în loguri)."""
    return JSONResponse(
        {
            "type": "about:blank",
            "title": "Internal Server Error",
            "status": 500,
            "code": "INTERNAL_ERROR",
            "detail": "A apărut o eroare neprevăzută. Încearcă din nou mai târziu.",
            "instance": context.path,
            "extensions": {"requestId": context.request_id},
        },
        status_code=500,
        media_type="application/problem+json",
    )


class RequestContextMiddleware:
    """Id de cerere, logul cererii și tratarea erorilor neprevăzute."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        context = RequestContext(
            request_id=_request_id(scope),
            method=scope["method"],
            path=scope["path"],
        )
        token = request_context.start(context)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = context.request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            logger.exception(
                "Eroare neprevăzută la %s %s", context.method, context.path
            )
            report_exception(exc, context)
            if response_started:
                raise  # răspunsul a început deja: nu mai putem trimite altul
            await _internal_error(context)(scope, receive, send_with_id)
        finally:
            logger.info(
                "request",
                extra={
                    "method": context.method,
                    "path": context.path,
                    "status": status,
                    "durationMs": round((time.perf_counter() - started) * 1000, 1),
                },
            )
            request_context.end(token)
