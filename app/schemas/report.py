"""Scheme pentru raportul de activitate (KAN-83; Swagger: `ReportSummary`)."""

import datetime as dt

from pydantic import Field, field_serializer

from app.core.time import to_api
from app.schemas.common import CamelModel
from app.schemas.payment import MoneyOut


class ReportPeriod(CamelModel):
    """Perioada raportului (zilele, inclusiv capetele)."""

    from_date: dt.date = Field(alias="from")
    to_date: dt.date = Field(alias="to")


class ReportTotals(CamelModel):
    """Rezervările din perioadă: înregistrate = viitoare + finalizate + anulate."""

    registered: int
    upcoming_confirmed: int
    completed: int
    cancelled: int


class FacilityReport(CamelModel):
    """Distribuția rezervărilor pe o facilitate."""

    facility_id: int
    facility_name: str
    upcoming: int
    completed: int
    cancelled: int
    total: int
    revenue: MoneyOut  # încasat net în perioadă (încasat − rambursat)


class MaintenanceReport(CamelModel):
    """Închiderile de mentenanță din perioadă și efectele lor."""

    closures: int
    bookings_cancelled: int
    quotas_refunded: int
    users_notified: int


class ReportRevenue(CamelModel):
    """Încasările din perioadă: plățile încasate (după data plății) și
    rambursările încheiate (după data rambursării)."""

    collected: MoneyOut
    refunded: MoneyOut
    net: MoneyOut
    reduced_price_bookings: int  # plăți încasate la preț redus
    full_price_bookings: int  # plăți încasate la preț întreg


class ReportSummary(CamelModel):
    """Raportul de activitate: doar numere agregate, fără date personale."""

    period: ReportPeriod
    totals: ReportTotals
    by_facility: list[FacilityReport]
    maintenance: MaintenanceReport
    revenue: ReportRevenue
    note: str


# ---------- KAN-113: raportul lunar pe e-mail ----------
class MonthlyReportSent(CamelModel):
    """Rezultatul trimiterii imediate a raportului lunar."""

    month: str  # YYYY-MM
    sent_to: str
    # False = e-mailurile sunt simulate (EMAIL_MODE=simulated): nu a plecat nimic.
    delivered: bool


class MonthlyReportDelivery(CamelModel):
    """O trimitere programată a raportului lunar (istoric)."""

    month: str  # YYYY-MM
    admin_id: int
    admin_name: str
    status: str  # queued / sent / retrying / failed
    attempts: int
    last_error: str | None = None
    sent_at: dt.datetime | None = None

    @field_serializer("sent_at")
    def _with_offset(self, value: dt.datetime | None) -> str | None:
        return to_api(value).isoformat() if value is not None else None
