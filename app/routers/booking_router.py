"""Endpoint-uri pentru rezervări: CRUD (cerința 3.6)."""

import math
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Header, Query, Response, status

from app.core.exceptions import NotFoundError
from app.core.time import to_local_naive
from app.models import BookingStatus
from app.repositories.booking_repository import BookingScope
from app.repositories.facility_repository import FacilityRepository
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.booking import (
    BookingCreate,
    BookingOut,
    BookingPage,
    BookingUpdate,
    CancelRequest,
    CancelResult,
    ReleaseEarlyRequest,
)
from app.schemas.payment import PriceQuoteOut
from app.services.booking_service import BookingService
from app.services.payment_flow_service import PaymentFlowService
from app.services.payment_service import PaymentService
from app.services.quota_service import is_reduced

router = APIRouter(prefix="/bookings", tags=["Bookings"])


@router.post(
    "",
    response_model=BookingOut,
    status_code=status.HTTP_201_CREATED,
    summary="Creează o rezervare",
)
def create_booking(
    body: BookingCreate,
    response: Response,
    user: CurrentUser,
    db: DbSession,
    # Acceptat ca în Swagger. Un dublu-click este oprit oricum de regula
    # „ai deja o rezervare în acest interval" (409 USER_ALREADY_BOOKED).
    idempotency_key: Annotated[str | None, Header()] = None,
) -> BookingOut:
    service = BookingService(db)
    booking = service.create(
        user, body.facility_id, body.start_time, body.end_time, body.expected_price
    )
    response.headers["Location"] = f"/v1/bookings/{booking.id}"
    return service.present(booking)


@router.get(
    "/price-quote",
    response_model=PriceQuoteOut,
    summary="Prețul unei rezervări",
    description=(
        "Cât ar plăti utilizatorul curent pentru intervalul ales: preț redus (primele "
        "4 rezervări ale lunii pentru studenți și cadre didactice) sau preț întreg. "
        "Valoarea se retrimite în `POST /bookings` ca `expectedPrice`."
    ),
)
def price_quote(
    user: CurrentUser,
    db: DbSession,
    facility_id: Annotated[int, Query(alias="facilityId", ge=1, le=2_147_483_647)],
    start_time: Annotated[datetime, Query(alias="startTime")],
) -> PriceQuoteOut:
    facility = FacilityRepository(db).get(facility_id)
    if facility is None:
        raise NotFoundError(f"Facilitatea {facility_id} nu există.")
    return PaymentFlowService(db).price_quote(
        user, facility, to_local_naive(start_time)
    )


@router.get(
    "",
    response_model=BookingPage,
    summary="Rezervările mele (upcoming / history / all)",
)
def list_bookings(
    user: CurrentUser,
    db: DbSession,
    scope: BookingScope = BookingScope.UPCOMING,
    booking_status: Annotated[BookingStatus | None, Query(alias="status")] = None,
    facility_id: Annotated[int | None, Query(alias="facilityId")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> BookingPage:
    service = BookingService(db)
    items, total = service.list_for_user(
        user, scope, page, page_size, booking_status, facility_id
    )
    payments = service.payments.by_bookings(b.id for b in items)
    return BookingPage(
        items=[service.present(b, payments.get(b.id)) for b in items],
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.get("/{booking_id}", response_model=BookingOut, summary="Detalii rezervare")
def get_booking(booking_id: int, user: CurrentUser, db: DbSession) -> BookingOut:
    service = BookingService(db)
    return service.present(service.get(user, booking_id))


@router.patch(
    "/{booking_id}",
    response_model=BookingOut,
    summary="Mută rezervarea în alt interval",
)
def reschedule_booking(
    booking_id: int, body: BookingUpdate, user: CurrentUser, db: DbSession
) -> BookingOut:
    service = BookingService(db)
    booking = service.reschedule(user, booking_id, body.start_time, body.end_time)
    return service.present(booking)


@router.post(
    "/{booking_id}/cancel",
    response_model=CancelResult,
    summary="Anulează rezervarea",
)
def cancel_booking(
    booking_id: int,
    user: CurrentUser,
    db: DbSession,
    # Motivul (opțional) se salvează în `bookings.cancel_reason`.
    body: CancelRequest | None = None,
) -> CancelResult:
    service = BookingService(db)
    booking, notified, refund = service.cancel(
        user, booking_id, body.reason if body else None
    )
    return CancelResult(
        booking=service.present(booking),
        quota_restored=is_reduced(booking),
        waitlist_notified=notified,
        refund=PaymentService.present_refund(refund) if refund else None,
    )


@router.post(
    "/{booking_id}/release-early",
    response_model=BookingOut,
    summary="Eliberează anticipat restul intervalului",
    description=(
        "KAN-40: „Pleci la 18:30? Anunță eliberarea anticipată.” Doar în timpul unei "
        "rezervări active și plătite; `releaseFrom` între acum și sfârșitul "
        "rezervării (rotunjit la minut). Rezervarea nu se anulează și nu se "
        "rambursează (`earlyReleasedAt`). Cei care au rezervare la aceeași facilitate "
        "imediat după sunt anunțați că pot începe mai devreme. Erori: 422 "
        "`BOOKING_NOT_IN_PROGRESS` / `INVALID_TIME_RANGE`, 409 `BOOKING_NOT_ACTIVE` / "
        "`BOOKING_ALREADY_RELEASED` / `BOOKING_NOT_PAID`."
    ),
)
def release_booking_early(
    booking_id: int, body: ReleaseEarlyRequest, user: CurrentUser, db: DbSession
) -> BookingOut:
    service = BookingService(db)
    booking, _ = service.release_early(user, booking_id, body.release_from)
    return service.present(booking)
