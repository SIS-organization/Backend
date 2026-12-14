"""Endpoint-uri pentru profilul utilizatorului curent."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from app.core.exceptions import NotFoundError
from app.core.time import now_local
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.admin_booking import QuotaOut
from app.schemas.notification_preferences import (
    NotificationPreferencesOut,
    NotificationPreferencesUpdate,
)
from app.schemas.push_device import PushDeviceIn, PushDeviceOut
from app.schemas.user import UserOut, UserUpdate
from app.services.notification_preferences_service import (
    NotificationPreferencesService,
)
from app.services.push_device_service import PushDeviceService
from app.services.quota_service import monthly_quota
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=UserOut, summary="Profilul utilizatorului curent")
def get_me(user: CurrentUser) -> UserOut:
    return UserService.present(user)


@router.patch(
    "/me", response_model=UserOut, summary="Actualizează profilul (nume, prenume)"
)
def update_me(body: UserUpdate, user: CurrentUser, db: DbSession) -> UserOut:
    updated = UserService(db).update_profile(user, body)
    return UserService.present(updated)


@router.get(
    "/me/quota",
    response_model=QuotaOut,
    summary="Rezervările lunii la preț redus",
    description=(
        "„3 din 4 rezervări la preț redus folosite”. Studenții și cadrele didactice "
        "au 4 pe lună; de la a 5-a, `nextPriceTier = full`. Publicul extern: "
        "`included = null`, mereu preț întreg. `month` = `YYYY-MM` (implicit luna "
        "curentă). Administratorii nu au rezervări la preț redus (404)."
    ),
)
def get_my_quota(
    user: CurrentUser,
    db: DbSession,
    month: Annotated[
        str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")
    ] = None,
) -> QuotaOut:
    moment = datetime.strptime(month, "%Y-%m") if month else now_local()
    quota = monthly_quota(db, user, moment)
    if quota is None:
        raise NotFoundError("Administratorii nu au rezervări la preț redus.")
    return quota


@router.get(
    "/me/notification-preferences",
    response_model=NotificationPreferencesOut,
    tags=["Users", "Notifications"],
    summary="Preferințele de notificare",
)
def get_notification_preferences(
    user: CurrentUser, db: DbSession
) -> NotificationPreferencesOut:
    """Canalele și matricea „Categorie × Canal” (KAN-52); fără preferințe
    salvate, e-mailul este pornit pentru toate categoriile."""
    return NotificationPreferencesService(db).get(user)


@router.put(
    "/me/notification-preferences",
    response_model=NotificationPreferencesOut,
    tags=["Users", "Notifications"],
    summary="Salvează preferințele de notificare",
    description=(
        "Incidentele urgente rămân întotdeauna active pe e-mail "
        "(`URGENT_CHANNEL_REQUIRED`); notificările în aplicație nu pot fi oprite "
        "(`IN_APP_REQUIRED`); push și SMS nu sunt disponibile (`CHANNEL_UNAVAILABLE`). "
        "Câmpurile și categoriile netrimise rămân neschimbate."
    ),
)
def update_notification_preferences(
    body: NotificationPreferencesUpdate, user: CurrentUser, db: DbSession
) -> NotificationPreferencesOut:
    """Salvează comutatoarele și categoriile trimise."""
    return NotificationPreferencesService(db).update(user, body)


# ---------- Dispozitivele pentru notificări push ----------
@router.post(
    "/me/push-devices",
    response_model=PushDeviceOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Users", "Notifications"],
    summary="Înregistrează un dispozitiv pentru notificări push",
    description=(
        "`token` este identificatorul dat de serviciul de push, `platform` este "
        "`web`, `android` sau `ios`. Același token trimis din nou actualizează "
        "înregistrarea (și o mută la contul curent). Răspunsul are `id`-ul "
        "folosit la ștergere; token-ul nu se trimite înapoi."
    ),
)
def register_push_device(
    body: PushDeviceIn, user: CurrentUser, db: DbSession
) -> PushDeviceOut:
    device = PushDeviceService(db).register(user, body)
    return PushDeviceOut.model_validate(device)


@router.delete(
    "/me/push-devices/{device_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    tags=["Users", "Notifications"],
    summary="Elimină un dispozitiv push",
    responses={404: {"description": "Dispozitivul nu există sau este al altcuiva."}},
)
def unregister_push_device(
    device_id: Annotated[int, Path(ge=1, le=2_147_483_647)],
    user: CurrentUser,
    db: DbSession,
) -> Response:
    PushDeviceService(db).remove(user, device_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
