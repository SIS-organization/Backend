"""Modelul (tabela) `university_activities`: cursurile și evenimentele USV."""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import (
    ActivityStatus,
    ActivityType,
    RecurrenceFrequency,
    pg_enum,
)
from app.models.mixins import TimestampMixin


class UniversityActivity(TimestampMixin, Base):
    """O activitate a universității, cu prioritate față de rezervări.

    Activitatea este „definiția”; fiecare apariție a ei (o dată sau săptămânal până
    la `recurrence_until`) este un `BlockedSlot` cu `activity_id` = acest id.
    """

    __tablename__ = "university_activities"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150))
    type: Mapped[ActivityType] = mapped_column(pg_enum(ActivityType, "activity_type"))
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id"))
    organizer: Mapped[str] = mapped_column(String(150))
    start_time: Mapped[datetime] = mapped_column(DateTime)  # prima apariție
    end_time: Mapped[datetime] = mapped_column(DateTime)
    recurrence: Mapped[RecurrenceFrequency] = mapped_column(
        pg_enum(RecurrenceFrequency, "recurrence_frequency"),
        default=RecurrenceFrequency.NONE,
    )
    recurrence_until: Mapped[date | None] = mapped_column(Date)
    calendar_message: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[ActivityStatus] = mapped_column(
        pg_enum(ActivityStatus, "activity_status"), default=ActivityStatus.PUBLISHED
    )
    created_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime)

    @property
    def code(self) -> str:
        """Codul afișat în interfață (ex. „ACT-122”)."""
        return f"ACT-{self.id}"
