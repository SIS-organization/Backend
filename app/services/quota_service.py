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


def monthly_quota(db: Session, user: User, moment: datetime) -> QuotaOut | None:
    """Cota din luna lui `moment`; None pentru administratori (nu rezervă în cont)."""
    first = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    resets_on = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    used = BookingRepository(db).count_user_month(user.id, first)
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


def uses_included_quota(user: User) -> bool:
    """Doar rezervările studenților consumă din cota inclusă."""
    return user.role == UserRole.STUDENT
