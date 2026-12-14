"""Acces la tabela `notification_deliveries` (KAN-84; doar interogări SQL)."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from app.models import DeliveryStatus, NotificationDelivery

# Livrările care așteaptă o încercare automată (coada de reîncercare).
DUE_STATUSES = (DeliveryStatus.QUEUED, DeliveryStatus.RETRYING)
# Livrările care încă nu au ajuns la destinatar (cele afișate administratorului
# în „notificări în așteptarea livrării”): coada plus cele eșuate definitiv.
PENDING_STATUSES = (*DUE_STATUSES, DeliveryStatus.FAILED)


@dataclass(frozen=True)
class DeliveryFilters:
    """Filtrele din `GET /admin/notification-deliveries` (toate opționale)."""

    status: DeliveryStatus | None = None
    channel: str | None = None
    day: date | None = None  # ziua creării, în ora locală


class NotificationDeliveryRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, delivery: NotificationDelivery) -> NotificationDelivery:
        """Adaugă livrarea în tranzacția curentă (fără commit)."""
        self.db.add(delivery)
        return delivery

    def get(self, delivery_id: int) -> NotificationDelivery | None:
        return self.db.get(NotificationDelivery, delivery_id)

    def get_for_update(self, delivery_id: int) -> NotificationDelivery | None:
        """Livrarea, blocată până la commit: două „Reîncearcă acum” simultane
        (sau o reîncercare manuală în timpul celei automate) nu o trimit de două ori."""
        return self.db.scalars(
            select(NotificationDelivery)
            .where(NotificationDelivery.id == delivery_id)
            .with_for_update(of=NotificationDelivery)
            .execution_options(populate_existing=True)
        ).one_or_none()

    def lock_due(self, now: datetime, limit: int) -> list[NotificationDelivery]:
        """Livrările scadente, blocate. `SKIP LOCKED`: dacă rulează mai multe
        procese (ex. mai mulți workeri uvicorn), fiecare ia alte livrări."""
        return list(
            self.db.scalars(
                select(NotificationDelivery)
                .where(
                    NotificationDelivery.status.in_(DUE_STATUSES),
                    NotificationDelivery.next_attempt_at <= now,
                )
                .order_by(NotificationDelivery.next_attempt_at, NotificationDelivery.id)
                .limit(limit)
                .with_for_update(of=NotificationDelivery, skip_locked=True)
            ).all()
        )

    def list_page(
        self, filters: DeliveryFilters, page: int, page_size: int
    ) -> tuple[list[NotificationDelivery], int]:
        """Livrările filtrate: întâi cele care nu au ajuns la destinatar (ca să
        apară pe prima pagină), apoi cele mai noi. Returnează (elemente, total)."""
        query = self._filtered(filters)
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        pending_first = case(
            (NotificationDelivery.status.in_(PENDING_STATUSES), 0), else_=1
        )
        items = self.db.scalars(
            query.order_by(
                pending_first,
                NotificationDelivery.created_at.desc(),
                NotificationDelivery.id.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return list(items), total or 0

    def count_pending(self) -> int:
        """Câte livrări nu au ajuns încă la destinatar (indiferent de filtre)."""
        return (
            self.db.scalar(
                select(func.count())
                .select_from(NotificationDelivery)
                .where(NotificationDelivery.status.in_(PENDING_STATUSES))
            )
            or 0
        )

    @staticmethod
    def _filtered(filters: DeliveryFilters) -> Select:
        query = select(NotificationDelivery)
        if filters.status is not None:
            query = query.where(NotificationDelivery.status == filters.status)
        if filters.channel is not None:
            query = query.where(NotificationDelivery.channel == filters.channel)
        if filters.day is not None:
            start = datetime.combine(filters.day, time.min)
            query = query.where(
                NotificationDelivery.created_at >= start,
                NotificationDelivery.created_at < start + timedelta(days=1),
            )
        return query
