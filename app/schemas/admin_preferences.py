"""Scheme pentru preferințele administratorului (KAN-83; Swagger: AdminPreferences)."""

from pydantic import ConfigDict, StrictBool

from app.schemas.common import CamelModel


class AdminPreferencesOut(CamelModel):
    """Preferințele salvate (sau cele implicite, dacă nu au fost salvate)."""

    email_incidents_and_cancellations: bool
    in_app_notifications: bool
    daily_activity_report: bool


class AdminPreferencesUpdate(CamelModel):
    """Corpul pentru PUT /admin/me/preferences: toate cele trei opțiuni.

    Doar `true` / `false` (nu „da”, 1 sau "true"); câmpurile necunoscute → 400.
    """

    model_config = ConfigDict(extra="forbid")

    email_incidents_and_cancellations: StrictBool
    in_app_notifications: StrictBool
    daily_activity_report: StrictBool
