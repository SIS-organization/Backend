"""Scheme pentru rezervările campusului și lista de așteptare (KAN-80)."""

import datetime as dt
from typing import Annotated, Literal

from pydantic import StringConstraints

from app.schemas.audit_log import AuditLogEntryOut
from app.schemas.booking import BookingOut
from app.schemas.common import CamelModel, PageMeta
from app.schemas.waitlist import WaitlistEntryOut


class QuotaOut(CamelModel):
    """Cota lunară a unui utilizator (Swagger: Quota)."""

    month: str  # „2030-01”
    included: int | None  # rezervări incluse; null = nu se aplică
    used: int
    remaining: int | None
    resets_on: dt.date
    priority: bool  # cadrele didactice au prioritate
    limit_reached: bool
    applies_to: Literal["student", "professor_unlimited", "external_none"]


class BookingCounts(CamelModel):
    """Contoarele din filele paginii (aceleași filtre, fără filă)."""

    upcoming: int
    history: int
    cancelled: int
    waitlist: int


class AdminBookingPage(PageMeta):
    counts: BookingCounts
    items: list[BookingOut]


class AdminBookingDetails(BookingOut):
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
