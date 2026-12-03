"""Scheme pentru închiderile de mentenanță (KAN-56, KAN-57, KAN-58).

Conform Swagger: `IncidentCreate` (corpul pentru previzualizare și blocare) și
`IncidentPreview` (impactul calculat înainte de confirmare).
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_serializer

from app.core.time import to_api
from app.models.enums import IncidentType, UserRole
from app.schemas.common import CamelModel

# Canalele de notificare (Swagger: Channel).
Channel = Literal["push", "email", "sms", "in_app"]

PublicReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)
]
InternalNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class IncidentCreate(CamelModel):
    """Corpul pentru POST /admin/incidents/preview și POST /admin/incidents."""

    facility_id: int = Field(ge=1)
    type: IncidentType
    public_reason: PublicReason  # vizibil utilizatorilor
    internal_note: InternalNote | None = None  # doar pentru administratori
    start_time: datetime
    end_time: datetime
    notify_channels: list[Channel] = Field(
        default_factory=lambda: ["sms", "push", "email"], max_length=4
    )
    # Obligatoriu `true` la blocare (KAN-57); ignorat la previzualizare.
    confirmed: bool = False


class AffectedBookingImpact(CamelModel):
    """O rezervare care ar fi anulată de blocare."""

    booking_id: int
    code: str
    user_name: str
    user_role: UserRole
    start_time: datetime
    end_time: datetime
    quota_will_be_refunded: bool

    @field_serializer("start_time", "end_time")
    def _with_offset(self, value: datetime) -> str:
        return to_api(value).isoformat()


class IncidentPreviewOut(CamelModel):
    """Impactul blocării, calculat fără nicio modificare („Ciornă”)."""

    facility_id: int
    start_time: datetime
    end_time: datetime
    duration_hours: float
    affected_bookings: list[AffectedBookingImpact]
    affected_count: int
    quota_refunds: int
    # Persoane de pe lista de așteptare care primesc doar informare (nu ofertă).
    waitlist_informed: int
    channels: list[Channel]
    # Amprenta impactului; retrimisă la blocare, arată dacă s-a schimbat între timp.
    impact_token: str

    @field_serializer("start_time", "end_time")
    def _with_offset(self, value: datetime) -> str:
        return to_api(value).isoformat()
