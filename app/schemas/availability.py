"""Scheme pentru disponibilitatea unei facilități."""

import datetime as dt
from enum import Enum

from app.schemas.common import CamelModel


class SlotStatus(str, Enum):
    """Starea unui interval orar."""

    FREE = "free"  # se poate rezerva
    BOOKED = "booked"  # toate locurile sunt rezervate
    CLASS = "class"  # ocupat de o activitate a universității
    MAINTENANCE = "maintenance"  # mentenanță / facilitate indisponibilă
    PAST = "past"  # a început deja


class AvailabilitySlot(CamelModel):
    """Un interval de o oră."""

    facility_id: int
    date: dt.date
    hour: int  # ora de început (ora locală)
    status: SlotStatus
    capacity: int  # câte rezervări simultane suportă facilitatea
    free_spots: int  # câte locuri mai sunt libere (0 dacă nu se poate rezerva)


class AvailabilityOut(CamelModel):
    items: list[AvailabilitySlot]
