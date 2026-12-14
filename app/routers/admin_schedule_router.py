"""KAN-79: `GET /admin/schedule` – orarul universitar al zilei.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from app.routers.dependencies import DbSession
from app.schemas.schedule import AdminScheduleOut
from app.services.schedule_service import ScheduleService

router = APIRouter(prefix="/schedule", tags=["Admin – Orar"])


@router.get(
    "",
    response_model=AdminScheduleOut,
    summary="Orarul universitar al zilei",
    description=(
        "Tabelul „Orarul universitar” (activitățile USV și închiderile de "
        "mentenanță din programul zilei) și cardurile de stare pe facilitate. "
        "`facilityId` restrânge doar tabelul (omis = toate facilitățile)."
    ),
)
def get_schedule(
    db: DbSession,
    day: Annotated[date, Query(alias="date", description="Ziua, YYYY-MM-DD")],
    facility_id: Annotated[int | None, Query(alias="facilityId", ge=1)] = None,
) -> AdminScheduleOut:
    return ScheduleService(db).day(day, facility_id)
