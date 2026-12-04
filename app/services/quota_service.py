"""Cota lunară a unui utilizator, în forma `Quota` din Swagger.

Studenții au `monthly_included_bookings` rezervări incluse pe lună; cadrele
didactice nu au limită (și au prioritate), publicul extern nu are cotă inclusă.
Se socotesc rezervările neanulate care încep în luna respectivă, deci o rezervare
anulată (de oricine) își restituie automat locul din cotă.
Aici cota doar se calculează pentru afișare; impunerea ei la creare este KAN-33.
"""

from datetime import date, datetime

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import User, UserRole
from app.repositories.booking_repository import BookingRepository
from app.schemas.admin_booking import QuotaOut


def month_start(moment: datetime) -> datetime:
    """Prima clipă a lunii lui `moment`."""
    return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def quota_from_used(user: User, used: int, first: datetime) -> QuotaOut | None:
    """Cota din luna care începe la `first`, știind câte rezervări s-au folosit.

    None pentru administratori (nu rezervă în nume propriu, deci nu au cotă).
    """
    resets_on = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    common = {"month": f"{first:%Y-%m}", "used": used, "resets_on": resets_on}
    if user.role == UserRole.STUDENT:
        included = get_settings().monthly_included_bookings
        return QuotaOut(
            **common,
            included=included,
            remaining=max(0, included - used),
            priority=False,
            limit_reached=used >= included,
            applies_to="student",
        )
    if user.role == UserRole.PROFESSOR:
        return QuotaOut(
            **common,
            included=None,
            remaining=None,
            priority=True,
            limit_reached=False,
            applies_to="professor_unlimited",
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


def uses_included_quota(user: User) -> bool:
    """Doar rezervările studenților consumă din cota inclusă."""
    return user.role == UserRole.STUDENT
