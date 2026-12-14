"""Scheme pentru evaluarea facilităților după o rezervare (KAN-108)."""

from datetime import datetime
from typing import Annotated

from pydantic import Field, StringConstraints, field_serializer

from app.core.time import to_api
from app.schemas.common import CamelModel, PageMeta

# Comentariul se curăță de spații la capete ÎNAINTE de verificarea lungimii.
Comment = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class RatingIn(CamelModel):
    """Corpul pentru `PUT /bookings/{id}/rating`."""

    score: int = Field(ge=1, le=5, description="Nota, de la 1 la 5")
    comment: Comment | None = Field(
        default=None, description="Opțional, cel mult 500 de caractere"
    )


class RatingOut(CamelModel):
    """Evaluarea unei rezervări (a utilizatorului curent)."""

    booking_id: int
    facility_id: int
    score: int
    comment: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_serializer("created_at", "updated_at")
    def _with_offset(self, value: datetime) -> str:
        return to_api(value).isoformat()


class FacilityRatingSummary(CamelModel):
    """Media facilității: `average` cu o zecimală (None fără evaluări)."""

    average: float | None = None
    count: int = 0


class FacilityReviewOut(CamelModel):
    """O evaluare afișată la facilitate. Fără numele autorului (confidențialitate)."""

    score: int
    comment: str | None = None
    created_at: datetime

    @field_serializer("created_at")
    def _with_offset(self, value: datetime) -> str:
        return to_api(value).isoformat()


class FacilityReviewPage(PageMeta):
    """Evaluările unei facilități, cele mai noi primele, cu media."""

    summary: FacilityRatingSummary
    items: list[FacilityReviewOut]
