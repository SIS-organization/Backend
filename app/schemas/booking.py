"""Scheme pentru rezervări (conform schemele `Booking` din Swagger)."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import ConfigDict, Field, field_serializer

from app.core.time import to_api
from app.models.enums import BookingStatus, CancellationSource, PriceTier, UserRole
from app.schemas.common import CamelModel, PageMeta
from app.schemas.facility import FacilitySummary
from app.schemas.payment import MoneyOut, PaymentSummaryOut, RefundOut

# Starea din API: cea din baza de date sau `pending_payment` (rezervare confirmată
# în baza de date, care ține intervalul, dar nu a fost încă plătită).
ApiBookingStatus = BookingStatus | Literal["pending_payment"]


class BookingUser(CamelModel):
    id: int
    name: str
    role: UserRole


class BookingCreate(CamelModel):
    """Corpul pentru POST /bookings."""

    facility_id: int
    start_time: datetime
    end_time: datetime
    # Prețul afișat utilizatorului (din GET /bookings/price-quote). Dacă prețul
    # calculat acum e altul → 409 PRICE_CHANGED, fără să se creeze rezervarea.
    expected_price: Decimal | None = Field(
        default=None, ge=0, le=10_000, decimal_places=2
    )
    # Acceptate ca în Swagger, dar încă neutilizate.
    allow_paid_extra: bool = False
    notes: str | None = Field(default=None, max_length=300)


class BookingUpdate(CamelModel):
    """Corpul pentru PATCH /bookings/{id} (mutarea rezervării în alt interval)."""

    start_time: datetime
    end_time: datetime


class ReleaseEarlyRequest(CamelModel):
    """Corpul pentru POST /bookings/{id}/release-early (KAN-40)."""

    model_config = ConfigDict(extra="forbid")

    # Momentul de la care se eliberează restul intervalului (în interiorul
    # rezervării, cel mai devreme acum).
    release_from: datetime


class CancelRequest(CamelModel):
    """Corpul (opțional) pentru POST /bookings/{id}/cancel."""

    reason: str | None = Field(default=None, max_length=300)


class BookingOut(CamelModel):
    """O rezervare în răspuns."""

    id: int
    code: str  # cod afișat în UI, ex. USV-0108-12
    facility: FacilitySummary
    user: BookingUser
    start_time: datetime
    end_time: datetime
    duration_minutes: int
    status: ApiBookingStatus
    # Tariful și prețul fixate la creare (null pentru rezervările de dinainte de
    # plăți), plata (null dacă prețul este 0 lei) și termenul de plată.
    price_tier: PriceTier | None = None
    price: MoneyOut | None = None
    payment: PaymentSummaryOut | None = None
    payment_due_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancelled_by: CancellationSource | None = None
    cancel_reason: str | None = None
    cancellable_until: datetime | None = None
    can_cancel: bool
    # KAN-40: rezervarea este în desfășurare (plătită) și poate fi eliberată acum.
    can_release_early: bool = False
    early_released_at: datetime | None = None
    # Setat când rezervarea a rezultat dintr-o mutare (lista de așteptare).
    replaced_booking_id: int | None = None
    created_at: datetime
    updated_at: datetime

    @field_serializer(
        "start_time",
        "end_time",
        "cancelled_at",
        "cancellable_until",
        "early_released_at",
        "payment_due_at",
        "created_at",
        "updated_at",
    )
    def _with_offset(self, value: datetime | None) -> str | None:
        local = to_api(value)
        return local.isoformat() if local else None


class BookingPage(PageMeta):
    items: list[BookingOut]


class CancelResult(CamelModel):
    booking: BookingOut
    quota_restored: bool  # rezervarea la preț redus a fost restituită
    waitlist_notified: int
    refund: RefundOut | None = None  # rambursarea integrală (dacă s-a plătit)


class QuickCancelOut(CamelModel):
    """`GET /bookings/quick-cancel/{token}`: rezumatul pentru pasul de confirmare."""

    booking: BookingOut
    can_cancel: bool
    # Codul erorii pe care l-ar da anularea (ex. CANCELLATION_WINDOW_EXPIRED).
    reason_if_not: str | None = None
