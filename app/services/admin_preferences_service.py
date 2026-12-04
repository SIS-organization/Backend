"""KAN-83: preferințele contului de administrator („Cont și preferințe”).

Fiecare administrator își vede și își salvează doar propriile preferințe (id-ul
vine din token, nu din cerere). Până la prima salvare se întorc valorile
implicite. O schimbare se scrie în jurnal (`preferences_updated`), în aceeași
tranzacție. Preferințele doar se păstrează aici; trimiterea alertelor pe e-mail
și a raportului zilnic ține de livrarea notificărilor (Epic 8).
"""

from sqlalchemy.orm import Session

from app.models import AuditEventType, User
from app.models.admin_preferences import DEFAULT_ADMIN_PREFERENCES
from app.repositories.admin_preferences_repository import AdminPreferencesRepository
from app.schemas.admin_preferences import AdminPreferencesOut, AdminPreferencesUpdate
from app.services.audit_service import AuditService

# Numele opțiunilor, în ordinea din ecran (pentru jurnal).
_LABELS = {
    "email_incidents_and_cancellations": "E-mail pentru incidente și anulări",
    "in_app_notifications": "Notificări în platformă",
    "daily_activity_report": "Raport zilnic de activitate",
}


def _on_off(value: bool) -> str:
    """„activ” / „oprit”."""
    return "activ" if value else "oprit"


class AdminPreferencesService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.preferences = AdminPreferencesRepository(db)
        self.audit = AuditService(db)

    def get(self, admin: User) -> AdminPreferencesOut:
        """Preferințele salvate sau, dacă nu există, cele implicite."""
        saved = self.preferences.get(admin.id)
        if saved is None:
            return AdminPreferencesOut(**DEFAULT_ADMIN_PREFERENCES)
        return AdminPreferencesOut.model_validate(saved)

    def update(self, admin: User, body: AdminPreferencesUpdate) -> AdminPreferencesOut:
        """Salvează toate cele trei opțiuni; o schimbare se scrie în jurnal."""
        saved = self.preferences.get_or_create_for_update(admin.id)
        changes: list[str] = []
        for field, label in _LABELS.items():
            old, new = getattr(saved, field), getattr(body, field)
            if old != new:
                changes.append(f"{label}: {_on_off(old)} → {_on_off(new)}")
                setattr(saved, field, new)
        if changes:
            self.audit.record(
                AuditEventType.PREFERENCES_UPDATED,
                "Preferințe actualizate",
                actor_id=admin.id,
                description="; ".join(changes),
                result="Salvate",
                reference=f"U-{admin.id}",
                target_user_id=admin.id,
            )
        self.db.commit()
        self.db.refresh(saved)
        return AdminPreferencesOut.model_validate(saved)
