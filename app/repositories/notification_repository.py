"""Acces la tabela `notifications` pentru centrul de notificări (KAN-50).

Fiecare interogare primește `user_id`: un utilizator vede și modifică doar
notificările lui (o notificare a altcuiva se comportă ca una inexistentă).
"""

from collections.abc import Collection, Iterable
from datetime import datetime

from sqlalchemy import Select, func, select, update
from sqlalchemy.orm import Session

from app.models import (
    DeliveryStatus,
    Notification,
    NotificationCategory,
    NotificationDelivery,
)


class NotificationRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def _filtered(
        self,
        user_id: int,
        categories: Collection[NotificationCategory] | None,
        read: bool | None,
    ) -> Select:
        """Notificările utilizatorului, cu filtrele opționale."""
        query = select(Notification).where(Notification.user_id == user_id)
        if categories is not None:
            query = query.where(Notification.category.in_(categories))
        if read is True:
            query = query.where(Notification.read_at.is_not(None))
        elif read is False:
            query = query.where(Notification.read_at.is_(None))
        return query

    def list_for_user(
        self,
        user_id: int,
        categories: Collection[NotificationCategory] | None,
        read: bool | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Notification], int]:
        """O pagină, cele mai noi primele; plus numărul total după filtre."""
        query = self._filtered(user_id, categories, read)
        total = self.db.scalar(select(func.count()).select_from(query.subquery())) or 0
        items = self.db.scalars(
            query.order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(items), total

    def unread_count(self, user_id: int) -> int:
        """Câte notificări necitite are utilizatorul."""
        return (
            self.db.scalar(
                select(func.count()).where(
                    Notification.user_id == user_id, Notification.read_at.is_(None)
                )
            )
            or 0
        )

    def get_for_user(
        self, user_id: int, notification_id: int, *, lock: bool = False
    ) -> Notification | None:
        """Notificarea, doar dacă aparține utilizatorului."""
        query = select(Notification).where(
            Notification.id == notification_id, Notification.user_id == user_id
        )
        if lock:
            query = query.with_for_update()
        return self.db.scalar(query)

    def mark_all_read(self, user_id: int, now: datetime) -> int:
        """Marchează ca citite toate necititele, într-o singură instrucțiune;
        întoarce câte au fost marcate."""
        result = self.db.execute(
            update(Notification)
            .where(Notification.user_id == user_id, Notification.read_at.is_(None))
            .values(read_at=now)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount or 0

    def delivered_channels(
        self, notification_ids: Iterable[int]
    ) -> dict[int, set[str]]:
        """Canalele externe pe care fiecare notificare a ajuns (trimise cu succes)."""
        ids = list(notification_ids)
        if not ids:
            return {}
        rows = self.db.execute(
            select(NotificationDelivery.notification_id, NotificationDelivery.channel)
            .where(
                NotificationDelivery.notification_id.in_(ids),
                NotificationDelivery.status.in_(
                    (DeliveryStatus.SENT, DeliveryStatus.DELIVERED)
                ),
            )
            .distinct()
        )
        channels: dict[int, set[str]] = {}
        for notification_id, channel in rows:
            channels.setdefault(notification_id, set()).add(channel)
        return channels
