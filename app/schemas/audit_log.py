"""Scheme pentru jurnalul de acțiuni (schema `AuditLogEntry` din Swagger)."""

from datetime import datetime

from pydantic import field_serializer

from app.core.time import to_api
from app.models.enums import AuditEventType, UserRole
from app.schemas.common import CamelModel, PageMeta


class AuditActor(CamelModel):
    """Cine a făcut acțiunea."""

    id: int
    name: str
    role: UserRole


class AuditLogEntryOut(CamelModel):
    """O intrare din jurnal: ce, când, cine și rezultatul."""

    id: int
    occurred_at: datetime
    type: AuditEventType
    title: str
    description: str | None = None
    actor: AuditActor | None = None  # None = acțiune a sistemului
    facility_id: int | None = None
    reference: str | None = None  # ex. „INC-204”, „USV-0108-12”
    result: str | None = None

    @field_serializer("occurred_at")
    def _with_offset(self, value: datetime) -> str:
        return to_api(value).isoformat()


class AuditLogPage(PageMeta):
    items: list[AuditLogEntryOut]
