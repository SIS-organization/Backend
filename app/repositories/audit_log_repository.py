"""Acces la tabela `audit_log` (doar interogări SQL, fără reguli de business)."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, joinedload

from app.models import AuditEventType, AuditLogEntry


@dataclass(frozen=True)
class AuditFilters:
    """Filtrele din `GET /admin/audit-log` (toate opționale)."""

    day: date | None = None  # ziua, în ora locală
    type: AuditEventType | None = None
    facility_id: int | None = None
    actor_id: int | None = None


class AuditLogRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, entry: AuditLogEntry) -> AuditLogEntry:
        """Adaugă intrarea în tranzacția curentă (fără commit)."""
        self.db.add(entry)
        self.db.flush()
        return entry

    def list_page(
        self, filters: AuditFilters, page: int, page_size: int
    ) -> tuple[list[AuditLogEntry], int]:
        """Intrările filtrate, cele mai noi primele. Returnează (elemente, total)."""
        query = self._filtered(filters)
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            self._ordered(query).offset((page - 1) * page_size).limit(page_size)
        ).all()
        return list(items), total or 0

    def list_all(self, filters: AuditFilters, limit: int) -> list[AuditLogEntry]:
        """Toate intrările filtrate (pentru export), cel mult `limit`."""
        query = self._ordered(self._filtered(filters)).limit(limit)
        return list(self.db.scalars(query).all())

    def list_for_incident(self, incident_id: int) -> list[AuditLogEntry]:
        """Istoricul unei închideri de mentenanță, în ordine cronologică."""
        return list(
            self.db.scalars(
                select(AuditLogEntry)
                .options(joinedload(AuditLogEntry.actor))
                .where(AuditLogEntry.incident_id == incident_id)
                .order_by(AuditLogEntry.occurred_at, AuditLogEntry.id)
            ).all()
        )

    def list_for_reference(self, reference: str) -> list[AuditLogEntry]:
        """Istoricul unui obiect după codul lui (ex. o rezervare), cronologic."""
        return list(
            self.db.scalars(
                select(AuditLogEntry)
                .options(joinedload(AuditLogEntry.actor))
                .where(AuditLogEntry.reference == reference)
                .order_by(AuditLogEntry.occurred_at, AuditLogEntry.id)
            ).all()
        )

    def last_profile_view(
        self, actor_id: int, target_user_id: int
    ) -> AuditLogEntry | None:
        """Ultima consultare a profilului `target_user_id` de către `actor_id`."""
        return self.db.scalars(
            select(AuditLogEntry)
            .where(
                AuditLogEntry.type == AuditEventType.USER_PROFILE_VIEWED,
                AuditLogEntry.actor_user_id == actor_id,
                AuditLogEntry.target_user_id == target_user_id,
            )
            .order_by(AuditLogEntry.occurred_at.desc(), AuditLogEntry.id.desc())
            .limit(1)
        ).first()

    @staticmethod
    def _filtered(filters: AuditFilters) -> Select:
        query = select(AuditLogEntry)
        if filters.day is not None:
            # `occurred_at` este ora locală: ziua = [00:00, 00:00 a doua zi).
            start = datetime.combine(filters.day, time.min)
            query = query.where(
                AuditLogEntry.occurred_at >= start,
                AuditLogEntry.occurred_at < start + timedelta(days=1),
            )
        if filters.type is not None:
            query = query.where(AuditLogEntry.type == filters.type)
        if filters.facility_id is not None:
            query = query.where(AuditLogEntry.facility_id == filters.facility_id)
        if filters.actor_id is not None:
            query = query.where(AuditLogEntry.actor_user_id == filters.actor_id)
        return query

    @staticmethod
    def _ordered(query: Select) -> Select:
        # Autorul se încarcă în aceeași interogare (fără o cerere pe rând).
        return query.options(joinedload(AuditLogEntry.actor)).order_by(
            AuditLogEntry.occurred_at.desc(), AuditLogEntry.id.desc()
        )
