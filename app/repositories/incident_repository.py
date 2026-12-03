"""Acces la tabela `incidents` (doar interogări SQL, fără reguli de business)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Incident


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
