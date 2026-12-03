"""Modelul (tabela) `incidents`: închiderile de mentenanță."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import IncidentStatus, IncidentType, pg_enum
from app.models.mixins import TimestampMixin

# Canalele de notificare permise (Swagger: Channel); verificate și de un CHECK în DB.
NOTIFY_CHANNELS = ("push", "email", "sms", "in_app")


class Incident(TimestampMixin, Base):
    """O închidere de mentenanță a unei facilități.

    Blocarea efectivă este un `BlockedSlot` cu `incident_id` = acest id.
    Contoarele (`affected_bookings`, `quotas_refunded`, `notified_users`) se
    salvează la confirmare.
    """

    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(primary_key=True)
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id"))
    type: Mapped[IncidentType] = mapped_column(pg_enum(IncidentType, "incident_type"))
    status: Mapped[IncidentStatus] = mapped_column(
        pg_enum(IncidentStatus, "incident_status"), default=IncidentStatus.ACTIVE
    )
    # Motivul vizibil utilizatorilor și nota internă (doar pentru administratori).
    public_reason: Mapped[str] = mapped_column(String(300))
    internal_note: Mapped[str | None] = mapped_column(String(500))
    start_time: Mapped[datetime] = mapped_column(DateTime)
    end_time: Mapped[datetime] = mapped_column(DateTime)
    notify_channels: Mapped[list[str]] = mapped_column(
        ARRAY(String(10)),
        server_default=text("ARRAY['sms', 'push', 'email']::varchar(10)[]"),
    )
    affected_bookings: Mapped[int] = mapped_column(default=0)
    quotas_refunded: Mapped[int] = mapped_column(default=0)
    notified_users: Mapped[int] = mapped_column(default=0)
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # Deblocarea anticipată (KAN-58).
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime)
    reopened_from: Mapped[datetime | None] = mapped_column(DateTime)
    reopened_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))

    @property
    def code(self) -> str:
        """Codul afișat în interfață (ex. „INC-204”)."""
        return self.code_for(self.id)

    @staticmethod
    def code_for(incident_id: int) -> str:
        """Codul unui incident știut doar după id (ex. dintr-un `BlockedSlot`)."""
        return f"INC-{incident_id}"
