"""Scheme pentru livrarea notificărilor (KAN-84; Swagger: `NotificationDelivery`)."""

from datetime import datetime
from typing import Literal

from pydantic import field_serializer

from app.core.time import to_api
from app.models.enums import DeliveryStatus
from app.schemas.common import CamelModel, PageMeta

# Canalele pe care se poate livra o alertă (Swagger: Channel).
DeliveryChannel = Literal["sms", "email", "push", "in_app"]


class NotificationDeliveryOut(CamelModel):
    """O livrare: canalul, starea, încercările și următoarea încercare automată."""

    id: int
    notification_id: int
    channel: DeliveryChannel
    status: DeliveryStatus
    reference: str | None = None  # ex. „USV-1021-042”, „INC-204”
    attempts: int
    last_error: str | None = None
    next_attempt_at: datetime | None = None  # None = nu mai urmează o încercare
    created_at: datetime

    @field_serializer("next_attempt_at", "created_at")
    def _with_offset(self, value: datetime | None) -> str | None:
        return to_api(value).isoformat() if value is not None else None


class NotificationDeliveryPage(PageMeta):
    # Câte livrări nu au ajuns încă la destinatar (în coadă, în reîncercare sau
    # eșuate), indiferent de filtre – „1 notificare în așteptarea livrării”.
    pending_retry_count: int
    items: list[NotificationDeliveryOut]
