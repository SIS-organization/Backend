"""Scheme pentru facilități (conform schemei `Facility` din Swagger)."""

import datetime as dt
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import field_serializer

from app.core.time import to_api
from app.models.enums import FacilityType
from app.schemas.common import CamelModel, PageMeta
from app.schemas.rating import FacilityRatingSummary


class Sport(CamelModel):
    code: str
    label: str


class Amenity(CamelModel):
    code: str
    label: str


class TimeSlot(CamelModel):
    """Un interval de timp, cu offset față de UTC (ex. +02:00)."""

    start_time: dt.datetime
    end_time: dt.datetime

    @field_serializer("start_time", "end_time")
    def _with_offset(self, value: dt.datetime) -> str:
        return to_api(value).isoformat()


class FacilityStatus(str, Enum):
    OPERATIONAL = "operational"
    UNDER_MAINTENANCE = "under_maintenance"
    UNIVERSITY_ACTIVITY = "university_activity"
    CLOSED = "closed"


class FacilityPricing(CamelModel):
    """Prețurile unui interval de 60 de minute, în lei (Swagger: FacilityPricing)."""

    currency: Literal["RON"] = "RON"
    full_price: Decimal
    reduced_price: Decimal

    @field_serializer("full_price", "reduced_price")
    def _as_number(self, value: Decimal) -> float:
        """Număr JSON (ex. 40.0); valorile au deja 2 zecimale din baza de date."""
        return float(value)


class FacilitySummary(CamelModel):
    """Facilitatea, în forma scurtă folosită în interiorul unei rezervări."""

    id: int
    name: str
    campus: str


class FacilityOut(FacilitySummary):
    """Facilitatea completă."""

    description: str
    image_url: str | None = None
    sports: list[Sport]
    amenities: list[Amenity]
    status: FacilityStatus
    status_note: str | None = None
    opening_time: str
    closing_time: str
    slot_duration_minutes: int
    timezone: str
    next_free_slot: TimeSlot | None = None
    pricing: FacilityPricing
    # Specifice bazei noastre de date (nu apar în Swagger):
    # media evaluărilor utilizatorilor (KAN-108).
    rating: FacilityRatingSummary = FacilityRatingSummary()
    type: FacilityType
    capacity: int  # rezervări simultane (ex. 4 culoare la bazin)


class FacilityPage(PageMeta):
    items: list[FacilityOut]
