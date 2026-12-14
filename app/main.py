"""Punctul de intrare al aplicației FastAPI."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logs import configure_logging
from app.core.monitoring import init_monitoring
from app.core.request_middleware import RequestContextMiddleware
from app.routers import (
    admin_router,
    auth_router,
    booking_router,
    facility_report_router,
    facility_router,
    health_router,
    notification_router,
    payment_router,
    public_router,
    sso_mock_router,
    user_router,
    waitlist_router,
)
from app.services import notification_worker

PROBLEM_JSON = "application/problem+json"


# Constrângerea din `schema.sql` (triggerul `trg_bookings_capacity`, KAN-14).
BOOKING_CAPACITY_CONSTRAINT = "bookings_capacity"


def _constraint(exc: IntegrityError) -> str | None:
    """Numele constrângerii încălcate, raportat de PostgreSQL (sau None)."""
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def _problem(
    request: Request,
    status_code: int,
    title: str,
    code: str,
    detail: str,
    errors: list[dict] | None = None,
    extensions: dict | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Răspuns de eroare în format RFC 7807."""
    body: dict = {
        "type": "about:blank",
        "title": title,
        "status": status_code,
        "code": code,
        "detail": detail,
        "instance": request.url.path,
    }
    if errors:
        body["errors"] = errors
    if extensions:
        body["extensions"] = extensions
    return JSONResponse(
        body, status_code=status_code, media_type=PROBLEM_JSON, headers=headers
    )


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Pornește procesul care trimite alertele pe SMS / e-mail / push (KAN-84)
    și îl oprește la închiderea aplicației. Dezactivat cu
    NOTIFICATION_WORKER_ENABLED=false (ex. în teste)."""
    task = None
    if get_settings().notification_worker_enabled:
        task = asyncio.create_task(notification_worker.run_forever())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def create_app() -> FastAPI:
    settings = get_settings()
    # KAN-92: loguri JSON și (dacă SENTRY_DSN e setat) monitorizarea erorilor.
    configure_logging(settings.log_level, settings.log_format)
    init_monitoring(
        settings.sentry_dsn.get_secret_value() if settings.sentry_dsn else None,
        settings.sentry_environment,
        settings.app_version,
    )
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="Rezervări pentru facilitățile sportive USV.",
        lifespan=lifespan,
    )

    # Id de cerere, logul fiecărei cereri și erorile 500 (KAN-92). Adăugat ÎNAINTE
    # de CORS, deci rulează în interiorul lui: și răspunsul 500 are antetele CORS,
    # ca frontend-ul să poată citi `requestId`.
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        # Frontend-ul poate citi id-ul cererii (de afișat la o eroare).
        expose_headers=["X-Request-ID"],
    )

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _problem(
            request,
            exc.status_code,
            exc.title,
            exc.code,
            exc.detail,
            extensions=exc.extensions,
            # RFC 6750: un 401 pentru Bearer trebuie să spună schema așteptată.
            headers={"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None,
        )

    @app.exception_handler(IntegrityError)
    async def handle_integrity(request: Request, exc: IntegrityError) -> JSONResponse:
        """Regula anti-suprapunere din baza de date (KAN-14) devine 409, la fel ca
        verificarea din aplicație. Apare doar dacă două cereri simultane trec
        amândouă de verificarea aplicației; tranzacția a doua este anulată."""
        if _constraint(exc) == BOOKING_CAPACITY_CONSTRAINT:
            return _problem(
                request,
                409,
                "Conflict",
                "SLOT_ALREADY_BOOKED",
                "Intervalul este deja rezervat.",
                extensions={"waitlistAvailable": True},
            )
        raise exc  # alte încălcări: eroare internă (500), ca până acum

    @app.exception_handler(RequestValidationError)
    async def handle_validation(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = [
            {
                "field": ".".join(str(part) for part in err["loc"][1:]),
                "message": err["msg"],
            }
            for err in exc.errors()
        ]
        return _problem(
            request,
            400,
            "Bad Request",
            "VALIDATION_ERROR",
            "Datele trimise nu sunt valide.",
            errors,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        title = HTTPStatus(exc.status_code).phrase
        code = "NOT_FOUND" if exc.status_code == 404 else "HTTP_ERROR"
        return _problem(request, exc.status_code, title, code, str(exc.detail))

    for router_module in (
        health_router,
        public_router,
        auth_router,
        facility_router,
        booking_router,
        waitlist_router,
        user_router,
        payment_router,
        notification_router,
        facility_report_router,
        admin_router,
    ):
        app.include_router(router_module.router, prefix="/v1")

    # Furnizorul SSO simulat există doar în modul `mock` (dezvoltare / demo).
    if settings.sso_mode == "mock":
        app.include_router(sso_mock_router.router, prefix="/v1")

    # ULTIMUL: prinde orice /admin/... încă neimplementat, sub aceeași gardă.
    app.include_router(admin_router.fallback_router, prefix="/v1")

    return app


app = create_app()
