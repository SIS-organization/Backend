"""Modelul (tabela) `audit_log`: jurnalul de acțiuni."""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import AuditEventType, pg_enum
from app.models.mixins import NOW_LOCAL
from app.models.user import User


class AuditLogEntry(Base):
    """O intrare din jurnal: cine (`actor_user_id`), ce (`type`, `title`) și când.

    Jurnalul se poate doar completa: un trigger din DB refuză UPDATE și DELETE.
    `actor_user_id` NULL înseamnă o acțiune a sistemului.
    """

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, server_default=NOW_LOCAL)
    type: Mapped[AuditEventType] = mapped_column(
        pg_enum(AuditEventType, "audit_event_type")
    )
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[str | None] = mapped_column(String(500))
    result: Mapped[str | None] = mapped_column(String(150))
    reference: Mapped[str | None] = mapped_column(String(50))  # ex. „INC-204”
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    facility_id: Mapped[int | None] = mapped_column(ForeignKey("facilities.id"))
    incident_id: Mapped[int | None] = mapped_column(ForeignKey("incidents.id"))
    activity_id: Mapped[int | None] = mapped_column(
        ForeignKey("university_activities.id")
    )

    # Autorul acțiunii (None pentru acțiunile sistemului).
    actor: Mapped[User | None] = relationship(foreign_keys=[actor_user_id])
