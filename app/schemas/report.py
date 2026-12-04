"""Scheme pentru raportul de activitate (KAN-83; Swagger: `ReportSummary`)."""

import datetime as dt

from pydantic import Field

from app.schemas.common import CamelModel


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


class MaintenanceReport(CamelModel):
    """Închiderile de mentenanță din perioadă și efectele lor."""

    closures: int
    bookings_cancelled: int
    quotas_refunded: int
    users_notified: int


class ReportSummary(CamelModel):
    """Raportul de activitate: doar numere agregate, fără date personale."""

    period: ReportPeriod
    totals: ReportTotals
    by_facility: list[FacilityReport]
    maintenance: MaintenanceReport
    note: str
