"""Scheme pentru raportul de activitate (KAN-83; Swagger: `ReportSummary`)."""

import datetime as dt

from pydantic import Field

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
