"""Acces la tabela `incidents` (doar interogări SQL, fără reguli de business)."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import Incident, IncidentStatus


@dataclass(frozen=True)
class IncidentFilters:
    """Filtrele din `GET /admin/incidents`.

    `status` este starea AFIȘATĂ: o blocare `active` a cărei perioadă a trecut
    este `closed` (vezi `IncidentService.status_of`), deci depinde de `now`.
    """

    date_from: date
    date_to: date
    now: datetime
    status: IncidentStatus | None = None
    facility_id: int | None = None


class IncidentRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, incident: Incident) -> Incident:
        """Salvează incidentul în tranzacția curentă (primește `id`)."""
        self.db.add(incident)
        self.db.flush()
        return incident

    def get(self, incident_id: int) -> Incident | None:
        return self.db.scalar(select(Incident).where(Incident.id == incident_id))

    def get_for_update(self, incident_id: int) -> Incident | None:
        """Incidentul, blocat până la commit (deblocările simultane se așteaptă)."""
        return self.db.scalar(
            select(Incident).where(Incident.id == incident_id).with_for_update()
        )

    def list_page(
        self, filters: IncidentFilters, page: int, page_size: int
    ) -> tuple[list[Incident], int]:
        """Blocările care închid facilitatea măcar o parte din zilele cerute,
        în ordinea începerii. Returnează (elemente, total)."""
        range_start = datetime.combine(filters.date_from, time.min)
        range_end = datetime.combine(filters.date_to + timedelta(days=1), time.min)
        # O blocare redeschisă anticipat ține doar până la ora redeschiderii.
        effective_end = func.coalesce(Incident.reopened_from, Incident.end_time)
        query = select(Incident).where(
            Incident.start_time < range_end, effective_end > range_start
        )
        if filters.facility_id is not None:
            query = query.where(Incident.facility_id == filters.facility_id)

        running = Incident.status == IncidentStatus.ACTIVE
        if filters.status == IncidentStatus.ACTIVE:
            query = query.where(running, Incident.end_time > filters.now)
        elif filters.status == IncidentStatus.CLOSED:
            query = query.where(
                or_(
                    Incident.status == IncidentStatus.CLOSED,
                    running & (Incident.end_time <= filters.now),
                )
            )
        elif filters.status == IncidentStatus.REOPENED_EARLY:
            query = query.where(Incident.status == IncidentStatus.REOPENED_EARLY)

        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            query.order_by(Incident.start_time, Incident.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return list(items), total or 0
