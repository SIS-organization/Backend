"""KAN-82: `/admin/facilities` – adăugarea, editarea și dezactivarea facilităților.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

from typing import Annotated

from fastapi import APIRouter, Path, Response, status

from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.admin_facility import FacilityWrite
from app.schemas.facility import FacilityOut
from app.services.admin_facility_service import AdminFacilityService
from app.services.facility_service import FacilityService

router = APIRouter(prefix="/facilities", tags=["Admin – Facilități"])

# Id-ul din cale: un număr pozitiv care încape în coloana `integer` din PostgreSQL
# (un număr mai mare primește 400, nu o eroare de bază de date).
FacilityId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=FacilityOut,
    summary="Adaugă o facilitate",
    description=(
        "Corpul `FacilityWrite`: `name` (2–100, unic fără să conteze literele mari, "
        "diacriticele sau spațiile), `sports` (cel puțin unul), `amenities`, "
        "`openingTime` / `closingTime` (ore fixe, `HH:00`, închiderea după "
        "deschidere), `description` (max. 500), `campus`, `imageUrl` (http/https), "
        "plus extensia `capacity` (1–50, implicit 1). Câmpurile necunoscute → 400. "
        "Nume folosit → 409 FACILITY_NAME_TAKEN. Se înregistrează în jurnal "
        "(`facility_created`)."
    ),
)
def create_facility(
    body: FacilityWrite, admin: CurrentUser, db: DbSession
) -> FacilityOut:
    facility = AdminFacilityService(db).create(admin, body)
    return FacilityService(db).present(facility)


@router.put(
    "/{facility_id}",
    response_model=FacilityOut,
    summary="Actualizează o facilitate",
    description=(
        "Înlocuiește câmpurile din `FacilityWrite` (unul opțional lipsă se golește; "
        "`campus` revine la „Campus USV”); `capacity` lipsă rămâne neschimbată. "
        "Programul nu poate lăsa în afară rezervări sau activități USV neîncheiate "
        "(409 FACILITY_HOURS_CONFLICT), capacitatea nu poate scădea sub rezervările "
        "dintr-un interval (409 FACILITY_CAPACITY_CONFLICT). Locurile noi (capacitate "
        "mai mare) se oferă listei de așteptare. Se înregistrează în jurnal "
        "(`facility_updated`) doar dacă s-a schimbat ceva."
    ),
)
def update_facility(
    facility_id: FacilityId, body: FacilityWrite, admin: CurrentUser, db: DbSession
) -> FacilityOut:
    facility = AdminFacilityService(db).update(admin, facility_id, body)
    return FacilityService(db).present(facility)


@router.delete(
    "/{facility_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Dezactivează o facilitate",
    description=(
        "Soft-delete: facilitatea rămâne în baza de date și în istoric (rezervări, "
        "jurnal), apare `closed` în catalog și nu mai poate fi rezervată. Rezervări "
        "active neîncheiate → 409 FACILITY_HAS_FUTURE_BOOKINGS (se anulează întâi); "
        "deja dezactivată → 409 FACILITY_ALREADY_INACTIVE. Intrările deschise din "
        "lista de așteptare se închid. Se înregistrează în jurnal "
        "(`facility_deactivated`)."
    ),
)
def deactivate_facility(
    facility_id: FacilityId, admin: CurrentUser, db: DbSession
) -> Response:
    AdminFacilityService(db).deactivate(admin, facility_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
