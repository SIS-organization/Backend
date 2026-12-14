"""Scheme pentru rezervările campusului și lista de așteptare (KAN-80)."""

import datetime as dt
from typing import Annotated, Literal

from pydantic import StringConstraints

from app.models.enums import PriceTier
from app.schemas.audit_log import AuditLogEntryOut
from app.schemas.booking import BookingOut, CancelResult
from app.schemas.common import CamelModel, PageMeta
from app.schemas.waitlist import WaitlistEntryOut


class QuotaOut(CamelModel):
    """Rezervările lunii la preț redus (Swagger: Quota).

    Studenții și cadrele didactice au 4 pe lună; de la a 5-a se plătește prețul
    întreg (rezervarea NU este refuzată). Publicul extern plătește mereu prețul
    întreg (`included = null`)."""

    month: str  # „2030-01”
    included: int | None  # rezervări la preț redus pe lună; null = nu se aplică
    used: int  # folosite (inclusiv cele în așteptarea plății)
    remaining: int | None
    resets_on: dt.date
    priority: bool  # cadrele didactice au prioritate
    limit_reached: bool  # următoarea rezervare din lună se plătește la preț întreg
    next_price_tier: PriceTier
    applies_to: Literal["student", "professor", "external_none"]


class BookingCounts(CamelModel):
    """Contoarele din filele paginii (aceleași filtre, fără filă)."""

    upcoming: int
    history: int
    cancelled: int
    waitlist: int


class AdminBookingOut(BookingOut):
    """Rezervarea văzută de administrator (aceleași câmpuri ca pentru titular,
    inclusiv tariful, prețul și plata)."""


class AdminBookingPage(PageMeta):
    counts: BookingCounts
    items: list[AdminBookingOut]


class AdminCancelResult(CancelResult):
    """Rezultatul anulării administrative, cu rambursarea plății (dacă a existat)."""

    booking: AdminBookingOut


class AdminBookingDetails(AdminBookingOut):
    """Rezervarea văzută de administrator: cu istoricul și cota titularului."""

    history: list[AuditLogEntryOut]
    user_quota: QuotaOut | None
    uses_included_quota: bool  # rezervarea consumă din cota lunară (studenți)
    quota_refunded: bool  # anulată, deci cota a fost restituită


CancelReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)
]


class AdminCancelRequest(CamelModel):
    """Corpul pentru POST /admin/bookings/{id}/cancel: motivul este obligatoriu."""

    reason: CancelReason


class AdminWaitlistPage(PageMeta):
    items: list[WaitlistEntryOut]
