"""Scheme pentru activitățile universității (KAN-55).

Conform Swagger: `ActivityCreate` (corpul pentru preview / creare / editare),
`UniversityActivity` (răspunsul) și `ActivityPreview`.
"""

from datetime import date, datetime
from typing import Annotated

from pydantic import Field, StringConstraints, field_serializer

from app.core.time import to_api
from app.models.enums import ActivityStatus, ActivityType, RecurrenceFrequency
from app.schemas.booking import BookingOut
from app.schemas.common import CamelModel, PageMeta
from app.schemas.payment import MoneyOut

# Textele se curăță de spații la capete ÎNAINTE de verificarea lungimii.
Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=150)
]
Organizer = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)
]
CalendarMessage = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=200)
]


class Recurrence(CamelModel):
    """Repetarea: o singură dată (`none`) sau săptămânal până la `until`."""

    frequency: RecurrenceFrequency = RecurrenceFrequency.NONE
    until: date | None = None  # obligatorie pentru `weekly`


class ActivityCreate(CamelModel):
    """Corpul pentru POST /admin/activities, /preview și PUT /admin/activities/{id}."""

    name: Name
    type: ActivityType
    facility_id: int = Field(ge=1)
    organizer: Organizer
    start_time: datetime
    end_time: datetime
    recurrence: Recurrence = Field(default_factory=Recurrence)
    calendar_message: CalendarMessage | None = None
    # Anulează rezervările suprapuse (utilizatorii sunt informați).
    resolve_conflicts: bool = False


class ActivityOut(CamelModel):
    """O activitate în răspuns (`UniversityActivity`); orele = prima apariție."""

    id: int
    code: str  # ex. ACT-12
    name: str
    type: ActivityType
    facility_id: int
    organizer: str
    start_time: datetime
    end_time: datetime
    recurrence: Recurrence
    calendar_message: str | None = None
    status: ActivityStatus
    created_by: int
    created_at: datetime

    @field_serializer("start_time", "end_time", "created_at")
    def _with_offset(self, value: datetime) -> str:
        return to_api(value).isoformat()


class ActivityPage(PageMeta):
    items: list[ActivityOut]


class ActivityPreviewOut(CamelModel):
    """Rezultatul verificării, fără nicio modificare în baza de date."""

    available: bool
    affected_bookings: list[BookingOut]
    overlapping_activities: list[ActivityOut]
    message: str
    # Plățile care se vor rambursa integral dacă rezervările sunt anulate.
    payments_to_refund: int
    refund_total: MoneyOut
