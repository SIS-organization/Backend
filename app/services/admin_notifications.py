"""Notificările din clopoțelul administratorilor (doar în aplicație).

Administratorii primesc o notificare când:
* un utilizator trimite o sesizare nouă (`facility_report_new`);
* o alertă către un utilizator nu a putut fi livrată după toate reîncercările
  (`delivery_failed`).

Le primesc doar administratorii activi care nu au oprit „Notificări în platformă”
(`admin_preferences.in_app_notifications`; fără rând salvat = pornit). Nu se
trimite nimic pe e-mail, SMS sau push: rândurile din `notifications` nu au
livrări externe, deci nu pot genera la rândul lor alte alerte eșuate.

Funcția doar adaugă rândurile în sesiune; tranzacția apelantului le salvează
odată cu restul modificărilor (totul sau nimic).
"""

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    AccessStatus,
    AdminPreferences,
    Notification,
    NotificationCategory,
    User,
    UserRole,
)

# Limitele coloanelor din `notifications` (titlul are cel mult 150 de caractere).
TITLE_MAX = 150

# Unde duce butonul din clopoțel (pagina din zona de administrare a frontendului).
ADMIN_LINKS = {
    NotificationCategory.FACILITY_REPORT_NEW: (
        "Vezi sesizările",
        "/admin/sesizari?stare=noi",
    ),
    NotificationCategory.DELIVERY_FAILED: ("Vezi jurnalul", "/admin/jurnal"),
}


def admin_recipients(db: Session) -> list[int]:
    """Id-urile administratorilor activi care primesc notificări în aplicație."""
    query = (
        select(User.id)
        .outerjoin(AdminPreferences, AdminPreferences.user_id == User.id)
        .where(
            User.role == UserRole.ADMINISTRATOR,
            User.access_status == AccessStatus.ACTIVE,
            or_(
                AdminPreferences.user_id.is_(None),
                AdminPreferences.in_app_notifications.is_(True),
            ),
        )
        .order_by(User.id)
    )
    return list(db.scalars(query))


def notify_admins(
    db: Session, category: NotificationCategory, title: str, body: str
) -> int:
    """Adaugă câte o notificare (doar în aplicație) fiecărui administrator care le
    primește. Întoarce câți administratori au fost anunțați."""
    recipients = admin_recipients(db)
    for user_id in recipients:
        db.add(
            Notification(
                user_id=user_id,
                category=category,
                title=title[:TITLE_MAX],
                body=body,
            )
        )
    return len(recipients)
