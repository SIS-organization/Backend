"""KAN-56: `/admin/incidents` – închiderile de mentenanță.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

from fastapi import APIRouter

from app.routers.dependencies import DbSession
from app.schemas.incident import IncidentCreate, IncidentPreviewOut
from app.services.incident_service import IncidentService

router = APIRouter(prefix="/incidents", tags=["Admin – Mentenanță"])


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
