"""Scheme pentru directorul de utilizatori al administratorului (KAN-81)."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import StringConstraints, field_serializer

from app.core.time import to_api
from app.models.enums import UserRole
from app.schemas.admin_booking import AdminBookingOut, QuotaOut
from app.schemas.common import CamelModel, PageMeta
from app.schemas.user import UserOut


class AdminUserRow(CamelModel):
    """Un rând din director (Swagger: AdminUserRow)."""

    id: int
    name: str
    email: str
    role: UserRole
    verification: str  # ex. „SSO USV · activ”
    quota_label: str  # ex. „2 / 4 utilizate”
    quota: QuotaOut | None


class UserTotals(CamelModel):
    """Totalurile pentru cardurile de sus (toată comunitatea, fără filtre)."""

    total: int
    students: int
    professors: int
    external: int


class AdminUserPage(PageMeta):
    totals: UserTotals
    items: list[AdminUserRow]


class AdminUserProfile(UserOut):
    """Profilul văzut de administrator: `User` + cota lunară + ultima autentificare.

    Baza de date nu păstrează telefon, facultate, departament sau campus, deci
    câmpurile din contract rămân `null` (nu inventăm date personale).
    """

    mobile_number: str | None = None
    faculty: str | None = None
    department: str | None = None
    campus: str | None = None
    quota: QuotaOut | None
    last_login_at: datetime | None

    @field_serializer("last_login_at")
    def _login_with_offset(self, value: datetime | None) -> str | None:
        return to_api(value).isoformat() if value is not None else None


AccessReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)
]


class AccessUpdate(CamelModel):
    """Corpul pentru PATCH /admin/users/{id}/access: starea nouă și motivul."""

    status: Literal["active", "suspended"]
    reason: AccessReason


class UserBookingsPage(PageMeta):
    items: list[AdminBookingOut]  # cu tariful, prețul și plata
