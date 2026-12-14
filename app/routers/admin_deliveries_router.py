"""KAN-84: `/admin/notification-deliveries` – livrarea alertelor și reîncercarea.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

import math
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query

from app.models import DeliveryStatus
from app.repositories.notification_delivery_repository import DeliveryFilters
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.notification_delivery import (
    NotificationDeliveryOut,
    NotificationDeliveryPage,
)
from app.services.notification_delivery_service import NotificationDeliveryService

router = APIRouter(prefix="/notification-deliveries", tags=["Admin – Audit"])

# Id-ul din adresă: număr pozitiv care încape în coloana `integer`.
DeliveryId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get(
    "",
    response_model=NotificationDeliveryPage,
    summary="Livrarea notificărilor",
    description=(
        "Starea alertelor automate. Livrările care nu au ajuns încă la destinatar "
        "apar primele; `pendingRetryCount` le numără indiferent de filtre."
    ),
)
def list_deliveries(
    db: DbSession,
    status: DeliveryStatus | None = None,
    channel: Literal["sms", "email", "push", "in_app"] | None = None,
    day: Annotated[
        date | None, Query(alias="date", description="Ziua creării, YYYY-MM-DD")
    ] = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> NotificationDeliveryPage:
    """Livrările filtrate, paginate."""
    service = NotificationDeliveryService(db)
    filters = DeliveryFilters(status=status, channel=channel, day=day)
    items, total, pending = service.list_page(filters, page, page_size)
    return NotificationDeliveryPage(
        items=[service.present(delivery) for delivery in items],
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
        pending_retry_count=pending,
    )


@router.get(
    "/{delivery_id}",
    response_model=NotificationDeliveryOut,
    summary="Detaliile livrării",
)
def get_delivery(delivery_id: DeliveryId, db: DbSession) -> NotificationDeliveryOut:
    service = NotificationDeliveryService(db)
    return service.present(service.get(delivery_id))


@router.post(
    "/{delivery_id}/retry",
    response_model=NotificationDeliveryOut,
    status_code=202,
    summary="Reîncearcă acum",
    description=(
        "Trimite imediat o notificare în așteptare sau eșuată și înregistrează "
        "încercarea în jurnal (`notification_retried`). O livrare deja trimisă → 409 "
        "`ALREADY_DELIVERED`. O alertă retrimisă nu reactivează o facilitate blocată."
    ),
)
def retry_delivery(
    delivery_id: DeliveryId, admin: CurrentUser, db: DbSession
) -> NotificationDeliveryOut:
    service = NotificationDeliveryService(db)
    return service.present(service.retry(admin, delivery_id))
