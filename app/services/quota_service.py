"""Rezervările lunii la preț redus („cota”), în forma `Quota` din Swagger.

Studenții și cadrele didactice au `monthly_included_bookings` (4) rezervări pe lună
la preț redus; de la a 5-a se plătește prețul întreg, fără ca rezervarea să fie
refuzată. Publicul extern (și administratorii, dacă rezervă) plătesc mereu prețul
întreg. Se socotesc rezervările neanulate la preț redus care încep în luna
respectivă (inclusiv cele în așteptarea plății), deci o rezervare anulată (de
oricine) își restituie automat locul la preț redus.
"""

from datetime import date, datetime

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Booking, PriceTier, User, UserRole
from app.repositories.booking_repository import BookingRepository
from app.schemas.admin_booking import QuotaOut

# Rolurile care au rezervări la preț redus.
REDUCED_ROLES = (UserRole.STUDENT, UserRole.PROFESSOR)


def month_start(moment: datetime) -> datetime:
    """Prima clipă a lunii lui `moment`."""
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def has_reduced_price(user: User) -> bool:
    """Studenții și cadrele didactice au rezervări la preț redus."""
    return user.role in REDUCED_ROLES


def is_reduced(booking: Booking) -> bool:
    """Rezervarea folosește una dintre cele 4 rezervări ale lunii la preț redus.
    Rezervările de dinainte de plăți (fără tarif) contează doar la studenți."""
    if booking.price_tier is not None:
        return booking.price_tier == PriceTier.REDUCED
    return booking.user.role == UserRole.STUDENT


def next_tier(user: User, used: int) -> PriceTier:
    """Tariful următoarei rezervări din lună, știind câte la preț redus s-au folosit."""
    if has_reduced_price(user) and used < get_settings().monthly_included_bookings:
        return PriceTier.REDUCED
    return PriceTier.FULL


def quota_from_used(user: User, used: int, first: datetime) -> QuotaOut | None:
    """Cota din luna care începe la `first`, știind câte rezervări la preț redus
    s-au folosit. None pentru administratori (nu au rezervări la preț redus)."""
    resets_on = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    common = {
        "month": f"{first:%Y-%m}",
        "used": used,
        "resets_on": resets_on,
        "next_price_tier": next_tier(user, used),
    }
    if has_reduced_price(user):
        included = get_settings().monthly_included_bookings
        return QuotaOut(
            **common,
            included=included,
            remaining=max(0, included - used),
            priority=user.role == UserRole.PROFESSOR,
            limit_reached=used >= included,
            applies_to="student" if user.role == UserRole.STUDENT else "professor",
        )
    if user.role == UserRole.EXTERNAL:
        return QuotaOut(
            **common,
            included=None,
            remaining=None,
            priority=False,
            limit_reached=False,
            applies_to="external_none",
        )
    return None


def monthly_quota(db: Session, user: User, moment: datetime) -> QuotaOut | None:
    """Cota din luna lui `moment` (o interogare pentru numărul de rezervări)."""
    first = month_start(moment)
    used = BookingRepository(db).count_user_month(user.id, first)
    return quota_from_used(user, used, first)
