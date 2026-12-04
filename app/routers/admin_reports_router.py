"""KAN-83: `/admin/reports` – raportul de activitate și exportul lui.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from app.routers.dependencies import DbSession
from app.schemas.report import ReportSummary
from app.services.report_service import MAX_PERIOD_DAYS, ReportService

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
    "/export",
    summary="Exportă raportul",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "Fișierul CSV."}},
)
def export_report(
    db: DbSession,
    date_from: DateFrom,
    date_to: DateTo,
    # Swagger prevede și `pdf` și `xlsx`; deocamdată doar CSV (celelalte → 400).
    export_format: Annotated[Literal["csv"], Query(alias="format")],
    facility_id: FacilityFilter = None,
) -> Response:
    """Raportul ca fișier CSV pentru Excel (UTF-8 cu BOM, separator „;”)."""
    content = ReportService(db).export_csv(date_from, date_to, facility_id)
    name = f"raport-activitate-{date_from.isoformat()}-{date_to.isoformat()}.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
