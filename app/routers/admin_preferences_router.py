"""KAN-83: `/admin/me/preferences` – preferințele contului de administrator.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
Fiecare administrator lucrează doar cu propriile preferințe (din token).
"""

from fastapi import APIRouter

from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.admin_preferences import AdminPreferencesOut, AdminPreferencesUpdate
from app.services.admin_preferences_service import AdminPreferencesService

router = APIRouter(prefix="/me", tags=["Admin – Preferințe"])


@router.get(
    "/preferences",
    response_model=AdminPreferencesOut,
    summary="Preferințele contului de administrator",
    description=(
        "Doar `inAppNotifications` (notificările din clopoțel; implicit `true`). "
        "Opțiunile pe e-mail din Swagger au fost scoase."
    ),
)
def get_preferences(admin: CurrentUser, db: DbSession) -> AdminPreferencesOut:
    return AdminPreferencesService(db).get(admin)


@router.put(
    "/preferences",
    response_model=AdminPreferencesOut,
    summary="Salvează preferințele administratorului",
    description=(
        "`inAppNotifications` este obligatoriu, doar `true` / `false`; câmpurile "
        "necunoscute (inclusiv vechile opțiuni pe e-mail) → 400. O schimbare se "
        "înregistrează în jurnal (`preferences_updated`)."
    ),
)
def update_preferences(
    body: AdminPreferencesUpdate, admin: CurrentUser, db: DbSession
) -> AdminPreferencesOut:
    return AdminPreferencesService(db).update(admin, body)
