"""Scheme pentru `/users/me/push-devices` (dispozitivele pentru notificări push)."""

from datetime import datetime
from enum import Enum

from pydantic import ConfigDict, Field, field_serializer, field_validator

from app.core.time import to_api
from app.schemas.common import CamelModel


class PushPlatform(str, Enum):
    """Platformele acceptate (conform Swagger)."""

    WEB = "web"
    ANDROID = "android"
    IOS = "ios"


class PushDeviceIn(CamelModel):
    """Corpul `POST /users/me/push-devices`. Câmpuri în plus → 400."""

    model_config = ConfigDict(extra="forbid")

    # Identificatorul dat de serviciul de push (FCM, APNs sau abonamentul Web Push).
    token: str = Field(min_length=1, max_length=4096)
    platform: PushPlatform

    @field_validator("token")
    @classmethod
    def _printable(cls, value: str) -> str:
        """Fără spații la capete și fără caractere de control."""
        value = value.strip()
        if not value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("Token-ul dispozitivului nu este valid.")
        return value


class PushDeviceOut(CamelModel):
    """Dispozitivul înregistrat. Extra față de Swagger (care nu are corp la 201):
    `id`-ul este necesar pentru `DELETE /users/me/push-devices/{deviceId}`.
    Token-ul nu se trimite înapoi."""

    id: int
    platform: PushPlatform
    created_at: datetime
    last_seen_at: datetime

    @field_serializer("created_at", "last_seen_at")
    def _with_offset(self, value: datetime) -> str:
        return to_api(value).isoformat()
