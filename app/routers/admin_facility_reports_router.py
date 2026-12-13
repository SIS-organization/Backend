"""KAN-109: `/admin/facility-reports` – sesizările tuturor utilizatorilor.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
Fotografia unei sesizări: `GET /facility-reports/{id}/photo` (permis și
administratorilor).
"""

import math
from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.models import ReportStatus
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.facility_report import (
    AdminFacilityReportOut,
    AdminFacilityReportPage,
    FacilityReportUpdate,
)
from app.services.facility_report_service import FacilityReportService

router = APIRouter(prefix="/facility-reports", tags=["Admin – Sesizări"])

ReportId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get(
    "",
    response_model=AdminFacilityReportPage,
    summary="Sesizările utilizatorilor",
    description=(
        "Cele mai noi primele, cu filtrele `status` și `facilityId`; `totals` are "
        "numărul sesizărilor pe fiecare stare (pentru file)."
    ),
)
def list_reports(
    db: DbSession,
    report_status: Annotated[ReportStatus | None, Query(alias="status")] = None,
    facility_id: Annotated[int | None, Query(alias="facilityId", ge=1)] = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> AdminFacilityReportPage:
    items, total, totals = FacilityReportService(db).admin_list(
        report_status, facility_id, page, page_size
    )
    return AdminFacilityReportPage(
        items=[FacilityReportService.present_admin(r) for r in items],
        totals=totals,
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.get(
    "/{report_id}",
    response_model=AdminFacilityReportOut,
    summary="Detaliile unei sesizări",
)
def get_report(report_id: ReportId, db: DbSession) -> AdminFacilityReportOut:
    return FacilityReportService.present_admin(
        FacilityReportService(db).admin_get(report_id)
    )


@router.patch(
    "/{report_id}",
    response_model=AdminFacilityReportOut,
    summary="Schimbă starea sesizării / răspunde",
    description=(
        "`status`: `new` → `in_progress` / `resolved`; `in_progress` → `resolved`; "
        "`resolved` → `in_progress` (redeschidere). Altfel 409 "
        "`INVALID_STATUS_TRANSITION`; aceeași stare fără răspuns nou → 409 "
        "`REPORT_STATUS_UNCHANGED`. `adminNote` (cel mult 500 de caractere, gol = "
        "șters) este văzut de autor. La o stare nouă, autorul primește o notificare "
        "în aplicație și pe e-mail. Fiecare schimbare apare în jurnalul de acțiuni."
    ),
)
def update_report(
    report_id: ReportId, body: FacilityReportUpdate, admin: CurrentUser, db: DbSession
) -> AdminFacilityReportOut:
    report = FacilityReportService(db).admin_update(admin, report_id, body)
    return FacilityReportService.present_admin(report)
