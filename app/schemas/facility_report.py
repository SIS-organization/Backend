"""Scheme pentru sesizările utilizatorilor despre facilități (KAN-109)."""

from datetime import datetime
from typing import Annotated

from pydantic import Field, StringConstraints, field_serializer, model_validator

from app.core.time import to_api
from app.models.enums import ReportStatus, UserRole
from app.schemas.common import CamelModel, PageMeta

# Textele se curăță de spații la capete ÎNAINTE de verificarea lungimii.
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=10, max_length=1000)
]
AdminNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class FacilityReportCreate(CamelModel):
    """Corpul pentru `POST /facility-reports`."""

    facility_id: int = Field(ge=1, le=2_147_483_647)
    # Opțional: rezervarea în timpul căreia a fost observată problema.
    booking_id: int | None = Field(default=None, ge=1, le=2_147_483_647)
    description: Description


class FacilityReportUpdate(CamelModel):
    """Corpul pentru `PATCH /admin/facility-reports/{id}` (cel puțin un câmp)."""

    status: ReportStatus | None = None
    admin_note: AdminNote | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> "FacilityReportUpdate":
        if self.status is None and self.admin_note is None:
            raise ValueError("Trimite `status` și / sau `adminNote`.")
        return self


class _Dates(CamelModel):
    @field_serializer("created_at", "updated_at", "resolved_at", check_fields=False)
    def _with_offset(self, value: datetime | None) -> str | None:
        return to_api(value).isoformat() if value is not None else None


class FacilityReportOut(_Dates):
    """O sesizare, așa cum o vede autorul ei."""

    id: int
    code: str  # ex. SES-12
    facility_id: int
    facility_name: str
    booking_id: int | None = None
    description: str
    status: ReportStatus
    has_photo: bool
    admin_note: str | None = None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None


class ReporterOut(CamelModel):
    """Autorul sesizării (doar pentru administratori, ca să-l poată contacta)."""

    id: int
    name: str
    email: str
    role: UserRole


class AdminFacilityReportOut(FacilityReportOut):
    """O sesizare în administrare: și autorul, și cine a rezolvat-o."""

    reporter: ReporterOut
    resolved_by: int | None = None


class FacilityReportPage(PageMeta):
    items: list[FacilityReportOut]


class ReportStatusTotals(CamelModel):
    """Câte sesizări are fiecare stare (pentru filele din administrare)."""

    new: int = 0
    in_progress: int = 0
    resolved: int = 0


class AdminFacilityReportPage(PageMeta):
    items: list[AdminFacilityReportOut]
    totals: ReportStatusTotals
