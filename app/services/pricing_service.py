"""Prețul unei rezervări: preț redus sau întreg.

Studenții și cadrele didactice plătesc prețul redus al facilității pentru primele
4 rezervări care încep într-o lună (se numără și cele în așteptarea plății; cele
anulate nu); de la a 5-a, prețul întreg. Publicul extern și administratorii
plătesc mereu prețul întreg. Prețul se fixează la crearea rezervării.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Facility, PriceTier, User
from app.repositories.booking_repository import BookingRepository
from app.services.quota_service import has_reduced_price, month_start, next_tier


@dataclass(frozen=True)
class Quote:
    """Prețul calculat pentru un utilizator, o facilitate și o lună."""

    tier: PriceTier
    amount: Decimal
    full_price: Decimal
    reduced_price: Decimal | None  # None pentru cine nu are preț redus
    reduced_remaining: int | None  # rezervări la preț redus rămase în lună

    @property
    def note(self) -> str:
        """Explicația afișată lângă preț."""
        if self.reduced_remaining is None:
            return "Preț întreg (fără rezervări la preț redus)."
        if self.tier == PriceTier.REDUCED:
            left = self.reduced_remaining - 1
            if left == 0:
                return "Ultima rezervare din lună la preț redus."
            return f"Preț redus · după aceasta mai ai {left} la preț redus în lună."
        return "Ai folosit cele 4 rezervări ale lunii la preț redus: preț întreg."


def quote(db: Session, user: User, facility: Facility, start: datetime) -> Quote:
    """Prețul unei rezervări noi care începe la `start` (ora locală)."""
    used = BookingRepository(db).count_user_month(user.id, month_start(start))
    tier = next_tier(user, used)
    reduced = has_reduced_price(user)
    included = get_settings().monthly_included_bookings
    return Quote(
        tier=tier,
        amount=facility.reduced_price
        if tier == PriceTier.REDUCED
        else facility.full_price,
        full_price=facility.full_price,
        reduced_price=facility.reduced_price if reduced else None,
        reduced_remaining=max(0, included - used) if reduced else None,
    )
