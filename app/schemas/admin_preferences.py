"""Scheme pentru preferințele administratorului (KAN-83; Swagger: AdminPreferences).

Diferență față de Swagger: rămâne doar `inAppNotifications`. Opțiunile pe e-mail
(`emailIncidentsAndCancellations`, `dailyActivityReport`) au fost scoase, pentru
că administratorii primesc doar notificări în aplicație.
"""

from pydantic import ConfigDict, StrictBool

from app.schemas.common import CamelModel


class AdminPreferencesOut(CamelModel):
    """Preferințele salvate (sau cele implicite, dacă nu au fost salvate)."""

    in_app_notifications: bool


class AdminPreferencesUpdate(CamelModel):
    """Corpul pentru PUT /admin/me/preferences.

    Doar `true` / `false` (nu „da”, 1 sau "true"); câmpurile necunoscute → 400
    (inclusiv vechile opțiuni pe e-mail).
    """

    model_config = ConfigDict(extra="forbid")

    in_app_notifications: StrictBool
