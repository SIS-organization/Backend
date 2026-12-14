"""Endpoint-urile centrului de notificări al utilizatorului (KAN-50).

Toate cer autentificare și lucrează doar cu notificările utilizatorului curent.
Rutele fixe (`/unread-count`, `/read-all`) sunt declarate înaintea celor cu id.
"""

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response, status

from app.models import NotificationCategory
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.notification import (
    NotificationOut,
    NotificationPage,
    NotificationTab,
    NotificationUpdate,
    UnreadCountOut,
)
from app.services.notification_service import NotificationService

router = APIRouter(prefix="/notifications", tags=["Notifications"])

# Id-ul din cale, în limitele coloanei `integer` din PostgreSQL (altfel 422, nu 500).
NotificationId = Annotated[int, Path(ge=1, le=2_147_483_647)]


@router.get("", response_model=NotificationPage, summary="Centrul de notificări")
def list_notifications(
    user: CurrentUser,
    db: DbSession,
    tab: NotificationTab = NotificationTab.ALL,
    read: bool | None = None,
    category: NotificationCategory | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> NotificationPage:
    """Notificările utilizatorului, cele mai noi primele, plus `unreadCount`."""
    return NotificationService(db).list_page(user, tab, read, category, page, page_size)


@router.get(
    "/unread-count",
    response_model=UnreadCountOut,
    summary="Numărul de notificări necitite",
)
def unread_count(user: CurrentUser, db: DbSession) -> UnreadCountOut:
    """Pentru insigna din meniu („Notificări 3”)."""
    return UnreadCountOut(unread_count=NotificationService(db).unread_count(user))


@router.post(
    "/read-all",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Marchează toate ca citite",
)
def read_all(user: CurrentUser, db: DbSession) -> Response:
    """Toate notificările necitite devin citite (contorul ajunge la 0)."""
    NotificationService(db).read_all(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{notification_id}",
    response_model=NotificationOut,
    summary="Detaliile unei notificări",
)
def get_notification(
    notification_id: NotificationId,
    user: CurrentUser,
    db: DbSession,
) -> NotificationOut:
    """Notificarea (fără s-o marcheze ca citită); 404 pentru notificările altora."""
    return NotificationService(db).get(user, notification_id)


@router.patch(
    "/{notification_id}",
    response_model=NotificationOut,
    summary="Marchează o notificare ca citită / necitită",
)
def update_notification(
    notification_id: NotificationId,
    body: NotificationUpdate,
    user: CurrentUser,
    db: DbSession,
) -> NotificationOut:
    """`{"read": true}` = citită, `{"read": false}` = din nou necitită."""
    return NotificationService(db).set_read(user, notification_id, body.read)
