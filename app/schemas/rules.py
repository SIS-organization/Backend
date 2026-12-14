"""Scheme pentru `GET /rules` (regulamentul platformei, conform Swagger)."""

from app.schemas.common import CamelModel


class Rule(CamelModel):
    """O regulă din „Ajutor și regulament”."""

    code: str
    title: str
    description: str


class RuleParameters(CamelModel):
    """Valorile pe care se bazează regulile (din configurarea serverului)."""

    slot_duration_minutes: int
    monthly_included_bookings: int
    payment_timeout_minutes: int
    currency: str
    min_cancellation_notice_hours: int
    reminder_lead_hours: int
    timezone: str


class RulesOut(CamelModel):
    """Răspunsul `GET /rules`."""

    version: str
    rules: list[Rule]
    parameters: RuleParameters
