"""KAN-80: `/admin/bookings` și `/admin/waitlist` – rezervările campusului.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

import math
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from app.core.exceptions import AppError
from app.core.search import SEARCH_MAX
from app.core.time import now_local
from app.models import PaymentStatus
from app.repositories.booking_repository import AdminBookingFilters, AdminBookingTab
from app.repositories.waitlist_repository import AdminWaitlistFilters
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.admin_booking import (
    AdminBookingDetails,
    AdminBookingPage,
    AdminCancelRequest,
    AdminCancelResult,
    AdminWaitlistPage,
)
from app.services.admin_booking_service import AdminBookingService

router = APIRouter(tags=["Admin – Rezervări"])

# Parametrii comuni ai listelor.
Search = Annotated[
    str | None,
    Query(max_length=SEARCH_MAX, description="Nume sau cod (ex. USV-0108-12)"),
]
FacilityId = Annotated[int | None, Query(alias="facilityId", ge=1)]
DateFrom = Annotated[date | None, Query(alias="from", description="YYYY-MM-DD")]
DateTo = Annotated[date | None, Query(alias="to", description="YYYY-MM-DD")]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100, alias="pageSize")]


def _check_period(date_from: date | None, date_to: date | None) -> None:
    if date_from and date_to and date_to < date_from:
        raise AppError(
            "Data `to` nu poate fi înaintea datei `from`.", code="VALIDATION_ERROR"
        )


def _filters(
    q: str | None,
    facility_id: int | None,
    user_id: int | None,
    date_from: date | None,
    date_to: date | None,
    payment_status: PaymentStatus | None = None,
) -> AdminBookingFilters:
    _check_period(date_from, date_to)
    return AdminBookingFilters(
        now=now_local(),
        q=(q or "").strip() or None,
        facility_id=facility_id,
        user_id=user_id,
        date_from=date_from,
        date_to=date_to,
        payment_status=payment_status,
    )


@router.get(
    "/bookings",
    response_model=AdminBookingPage,
    summary="Rezervările campusului",
    description=(
        "Filele **Viitoare / Istoric / Anulate** cu căutare după nume sau cod, "
        "facilitate, utilizator și perioadă (ziua începerii). `counts` are "
        "contoarele filelor și al listei de așteptare, cu aceleași filtre."
    ),
)
def list_bookings(
    db: DbSession,
    tab: AdminBookingTab = AdminBookingTab.UPCOMING,
    q: Search = None,
    facility_id: FacilityId = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    user_id: Annotated[int | None, Query(alias="userId", ge=1)] = None,
    payment_status: Annotated[
        PaymentStatus | None, Query(alias="paymentStatus", description="Starea plății")
    ] = None,
    page: Page = 1,
    page_size: PageSize = 20,
) -> AdminBookingPage:
    filters = _filters(q, facility_id, user_id, date_from, date_to, payment_status)
    listing = AdminBookingService(db).list_page(tab, filters, page, page_size)
    return AdminBookingPage(
        items=listing.items,
        counts=listing.counts,
        page=page,
        page_size=page_size,
        total_items=listing.total,
        total_pages=math.ceil(listing.total / page_size),
    )


@router.get(
    "/bookings/export",
    summary="Exportă lista de rezervări",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "Fișierul CSV."}},
)
def export_bookings(
    db: DbSession,
    tab: AdminBookingTab = AdminBookingTab.UPCOMING,
    facility_id: FacilityId = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    # Swagger prevede și `xlsx`; deocamdată doar CSV (`xlsx` → 400).
    export_format: Annotated[Literal["csv"], Query(alias="format")] = "csv",
) -> Response:
    """Fila ca fișier CSV pentru Excel (UTF-8 cu BOM, separator „;”)."""
    filters = _filters(None, facility_id, None, date_from, date_to)
    content = AdminBookingService(db).export_csv(tab, filters)
    name = f"rezervari-{tab.value}-{now_local():%Y-%m-%d}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            # Lista conține date personale: nu rămâne în cache-ul browserului.
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/bookings/{booking_id}",
    response_model=AdminBookingDetails,
    summary="Detalii rezervare (admin)",
    description=(
        "Include utilizatorul, cota lunară, plata (tarif, preț, stare) și istoricul "
        "din jurnal."
    ),
)
def get_booking(booking_id: int, db: DbSession) -> AdminBookingDetails:
    return AdminBookingService(db).details(booking_id)


@router.post(
    "/bookings/{booking_id}/cancel",
    response_model=AdminCancelResult,
    summary="Anulare administrativă",
    description=(
        "Eliberează intervalul și notifică utilizatorul; **restituie cota** și "
        "**rambursează integral** plata (`refund`; o plată neîncasată se anulează). "
        "Motivul "
        "(3–300 de caractere) este obligatoriu și, împreună cu identitatea "
        "administratorului, se păstrează în jurnal. Restricția de 2 ore **nu** se "
        "aplică. Rezervare deja anulată sau încheiată → 409 BOOKING_NOT_ACTIVE."
    ),
)
def cancel_booking(
    booking_id: int, body: AdminCancelRequest, admin: CurrentUser, db: DbSession
) -> AdminCancelResult:
    return AdminBookingService(db).cancel(admin, booking_id, body.reason)


@router.get(
    "/waitlist",
    response_model=AdminWaitlistPage,
    summary="Lista de așteptare (vedere administrator)",
    description=(
        "Informativ – „Lista de așteptare nu este o rezervare”. Cei care încă "
        "așteaptă (`active`, `offered`), în ordinea intervalului și a înscrierii."
    ),
)
def list_waitlist(
    db: DbSession,
    q: Annotated[
        str | None, Query(max_length=SEARCH_MAX, description="Numele persoanei")
    ] = None,
    facility_id: FacilityId = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    page: Page = 1,
    page_size: PageSize = 20,
) -> AdminWaitlistPage:
    _check_period(date_from, date_to)
    filters = AdminWaitlistFilters(
        q=(q or "").strip() or None,
        facility_id=facility_id,
        date_from=date_from,
        date_to=date_to,
    )
    items, total = AdminBookingService(db).waitlist_page(filters, page, page_size)
    return AdminWaitlistPage(
        items=items,
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )
