"""KAN-59: `GET /admin/audit-log` și exportul jurnalului.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

import math
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from app.models import AuditEventType
from app.repositories.audit_log_repository import AuditFilters
from app.routers.dependencies import DbSession
from app.schemas.audit_log import AuditLogPage
from app.services.audit_service import AuditService

router = APIRouter(prefix="/audit-log", tags=["Admin – Audit"])


@router.get("", response_model=AuditLogPage, summary="Jurnal de acțiuni")
def list_audit_log(
    db: DbSession,
    day: Annotated[
        date | None, Query(alias="date", description="Ziua (ora locală), YYYY-MM-DD")
    ] = None,
    event_type: Annotated[AuditEventType | None, Query(alias="type")] = None,
    facility_id: Annotated[int | None, Query(alias="facilityId", ge=1)] = None,
    actor_id: Annotated[
        int | None, Query(alias="actorId", ge=1, description="Autorul acțiunii")
    ] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> AuditLogPage:
    """Toate intervențiile, cele mai noi primele, fiecare cu autorul și ora."""
    service = AuditService(db)
    filters = AuditFilters(
        day=day, type=event_type, facility_id=facility_id, actor_id=actor_id
    )
    items, total = service.list_page(filters, page, page_size)
    return AuditLogPage(
        items=[service.present(entry) for entry in items],
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.get(
    "/export",
    summary="Exportă jurnalul",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "Fișierul CSV."}},
)
def export_audit_log(
    db: DbSession,
    day: Annotated[
        date | None, Query(alias="date", description="Ziua (ora locală), YYYY-MM-DD")
    ] = None,
    # Swagger prevede și `xlsx`; deocamdată doar CSV (`xlsx` → 400).
    export_format: Annotated[Literal["csv"], Query(alias="format")] = "csv",
) -> Response:
    """Fișier CSV pentru Excel (UTF-8 cu BOM, separator „;”)."""
    content = AuditService(db).export_csv(AuditFilters(day=day))
    name = f"jurnal-actiuni-{day.isoformat()}.csv" if day else "jurnal-actiuni.csv"
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            # Jurnalul conține date personale: nu rămâne în cache-ul browserului.
            "Cache-Control": "no-store",
        },
    )
