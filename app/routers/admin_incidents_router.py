"""`/admin/incidents` – închiderile de mentenanță (KAN-56, KAN-57, KAN-58, KAN-78).

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

import math
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.models import IncidentStatus
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.audit_log import AuditLogEntryOut
from app.schemas.incident import (
    IncidentCreate,
    IncidentOut,
    IncidentPage,
    IncidentPreviewOut,
    IncidentReopen,
)
from app.services.incident_service import IncidentService

router = APIRouter(prefix="/incidents", tags=["Admin – Mentenanță"])


@router.get(
    "",
    response_model=IncidentPage,
    summary="Lista incidentelor / închiderilor de mentenanță",
    description=(
        "Blocările care închid facilitatea măcar o parte din zilele `from`–`to` "
        "(implicit azi; `to` implicit = `from`), în ordinea începerii. Starea "
        "`closed` = blocare activă a cărei perioadă s-a încheiat."
    ),
)
def list_incidents(
    db: DbSession,
    incident_status: Annotated[IncidentStatus | None, Query(alias="status")] = None,
    facility_id: Annotated[int | None, Query(alias="facilityId", ge=1)] = None,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> IncidentPage:
    service = IncidentService(db)
    items, total = service.list_page(
        date_from=date_from,
        date_to=date_to,
        status=incident_status,
        facility_id=facility_id,
        page=page,
        page_size=page_size,
    )
    return IncidentPage(
        items=[service.present(i) for i in items],
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.post(
    "/preview",
    response_model=IncidentPreviewOut,
    summary="Previzualizează impactul unei blocări",
    description=(
        "Pasul „Impact înainte de confirmare”: rezervările care vor fi anulate, "
        "cotele restituite și persoanele de pe lista de așteptare informate. "
        "**Nu modifică** nimic. `impactToken` se retrimite la blocare; dacă "
        "impactul s-a schimbat între timp, blocarea cere o nouă revizuire."
    ),
)
def preview_incident(body: IncidentCreate, db: DbSession) -> IncidentPreviewOut:
    """Doar citire: nu se scrie nimic în baza de date și nici în jurnal."""
    return IncidentService(db).preview(body)


@router.post(
    "",
    response_model=IncidentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Blochează o facilitate (Închidere de mentenanță)",
    description=(
        "Necesită `confirmed=true` (altfel 422 CONFIRMATION_REQUIRED). Operațiunea "
        "este **atomică**: reverifică suprapunerile, blochează facilitatea pe "
        "perioadă, anulează doar rezervările suprapuse (restituie cotele "
        "studenților), creează notificările și scrie în jurnal – totul sau nimic. "
        "Cu `impactToken` din previzualizare, un impact schimbat între timp dă "
        "409 IMPACT_CHANGED_REVIEW_REQUIRED."
    ),
)
def create_incident(
    body: IncidentCreate, response: Response, admin: CurrentUser, db: DbSession
) -> IncidentOut:
    service = IncidentService(db)
    incident = service.create(admin, body)
    response.headers["Location"] = f"/v1/admin/incidents/{incident.id}"
    return service.present(incident)


@router.get(
    "/{incident_id}", response_model=IncidentOut, summary="Detaliile unui incident"
)
def get_incident(incident_id: int, db: DbSession) -> IncidentOut:
    service = IncidentService(db)
    return service.present(service.get(incident_id))


@router.post(
    "/{incident_id}/reopen",
    response_model=IncidentOut,
    summary="Deblocare anticipată",
    description=(
        "Redeschide facilitatea de la `reopenFrom` (oră fixă, în perioada blocării, "
        "nu în trecut), după confirmarea siguranței (`safetyConfirmed: true`, altfel "
        "422 SAFETY_CONFIRMATION_REQUIRED). Orele rămase redevin libere; rezervările "
        "anulate **nu** se reactivează. Incident care nu mai este activ → 409 "
        "INCIDENT_NOT_ACTIVE."
    ),
)
def reopen_incident(
    incident_id: int, body: IncidentReopen, admin: CurrentUser, db: DbSession
) -> IncidentOut:
    service = IncidentService(db)
    return service.present(service.reopen(admin, incident_id, body))


@router.get(
    "/{incident_id}/log",
    response_model=list[AuditLogEntryOut],
    summary="Jurnalul incidentului",
    description=(
        "Istoricul intervenției, în ordine cronologică: blocarea, rezervările "
        "anulate, cotele restituite, notificările și deblocarea anticipată."
    ),
)
def incident_log(incident_id: int, db: DbSession) -> list[AuditLogEntryOut]:
    return IncidentService(db).log(incident_id)
