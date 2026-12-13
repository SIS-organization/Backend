"""KAN-83: `/admin/reports` – raportul de activitate și exportul lui.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from app.routers.dependencies import DbSession
from app.schemas.occupancy import OccupancyReport
from app.schemas.report import ReportSummary
from app.services.occupancy_service import MAX_PERIOD_DAYS as OCCUPANCY_MAX_DAYS
from app.services.occupancy_service import OccupancyService
from app.services.report_service import MAX_PERIOD_DAYS, XLSX_TYPE, ReportService

router = APIRouter(prefix="/reports", tags=["Admin – Rapoarte"])

DateFrom = Annotated[date, Query(alias="from", description="Prima zi (YYYY-MM-DD)")]
DateTo = Annotated[date, Query(alias="to", description="Ultima zi (YYYY-MM-DD)")]
# Un număr pozitiv care încape în coloana `integer` din PostgreSQL.
FacilityFilter = Annotated[
    int | None, Query(alias="facilityId", ge=1, le=2_147_483_647)
]


@router.get(
    "/summary",
    response_model=ReportSummary,
    summary="Raport de activitate",
    description=(
        "Rezervările care încep în perioadă (`registered` = `upcomingConfirmed` + "
        "`completed` + `cancelled`), distribuția pe facilități și închiderile de "
        "mentenanță care încep în perioadă. Doar date agregate, fără informații "
        f"personale. `from` și `to` sunt obligatorii, cel mult {MAX_PERIOD_DAYS} de "
        "zile; `to` înaintea lui `from` → 400; facilitate inexistentă → 404."
    ),
)
def report_summary(
    db: DbSession,
    date_from: DateFrom,
    date_to: DateTo,
    facility_id: FacilityFilter = None,
) -> ReportSummary:
    return ReportService(db).summary(date_from, date_to, facility_id)


@router.get(
    "/occupancy",
    response_model=OccupancyReport,
    summary="Gradul de ocupare pe facilități, zile și ore",
    description=(
        "KAN-112: pentru fiecare facilitate (sau doar `facilityId`), în perioada "
        "`from`–`to` (zile întregi, cel mult "
        f"{OCCUPANCY_MAX_DAYS}): ore-loc din program (`places`), blocate de "
        "activități USV / mentenanță (`blocked`), disponibile, rezervate (rezervări "
        "neanulate) și libere; `rate` = rezervate / disponibile, în procente. "
        "Defalcat pe zile (`days`), zile ale săptămânii (`byWeekday`), ore (`byHour`) "
        "și pe harta „zi × oră” (`heatmap`), cu cele mai aglomerate (`busiest`) și "
        "cele mai goale (`quietest`) intervale. Doar date agregate. `to` înaintea "
        "lui `from` sau perioadă prea lungă → 400; facilitate inexistentă → 404."
    ),
)
def occupancy_report(
    db: DbSession,
    date_from: DateFrom,
    date_to: DateTo,
    facility_id: FacilityFilter = None,
) -> OccupancyReport:
    return OccupancyService(db).report(date_from, date_to, facility_id)


@router.get(
    "/export",
    summary="Exportă raportul",
    response_class=Response,
    description=(
        "Același raport ca fișier: `format=csv` (Excel, separator „;”), `xlsx` "
        "(registru Excel) sau `pdf` (document A4). Doar date agregate, fără "
        "informații personale; `Cache-Control: no-store`."
    ),
    responses={
        200: {
            "content": {"text/csv": {}, "application/pdf": {}, XLSX_TYPE: {}},
            "description": "Fișierul raportului.",
        }
    },
)
def export_report(
    db: DbSession,
    date_from: DateFrom,
    date_to: DateTo,
    export_format: Annotated[Literal["csv", "pdf", "xlsx"], Query(alias="format")],
    facility_id: FacilityFilter = None,
) -> Response:
    """Raportul ca fișier CSV, XLSX sau PDF, pentru filtrele date."""
    content, media_type = ReportService(db).export_file(
        date_from, date_to, facility_id, export_format
    )
    name = (
        f"raport-activitate-{date_from.isoformat()}-{date_to.isoformat()}"
        f".{export_format}"
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
