"""Notificările administratorilor doar în aplicație.

* `admin_preferences`: se scot coloanele pentru e-mail
  (`email_incidents_and_cancellations`, `daily_activity_report`); rămâne doar
  `in_app_notifications` (clopoțelul din administrare);
* `notification_category`: valorile noi `facility_report_new` (sesizare nouă) și
  `delivery_failed` (o alertă către un utilizator nu a putut fi livrată), folosite
  doar pentru notificările administratorilor.

Aceleași modificări sunt și în database/schema.sql (valorile noi la sfârșitul
listei, unde le pune și `ADD VALUE`).

Revizia: 0005
Revizia anterioară: 0004
Creată: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Scoate opțiunile pe e-mail și adaugă cele două categorii (dacă lipsesc)."""
    op.execute(
        "ALTER TABLE admin_preferences "
        "DROP COLUMN IF EXISTS email_incidents_and_cancellations, "
        "DROP COLUMN IF EXISTS daily_activity_report"
    )
    op.execute(
        "ALTER TYPE notification_category ADD VALUE IF NOT EXISTS 'facility_report_new'"
    )
    op.execute(
        "ALTER TYPE notification_category ADD VALUE IF NOT EXISTS 'delivery_failed'"
    )


def downgrade() -> None:
    """Readuce coloanele, cu valorile implicite de dinainte (alegerile salvate pentru
    e-mail se pierd). Valorile din `notification_category` rămân: PostgreSQL nu
    poate șterge o valoare dintr-un tip enumerat, iar codul vechi nu le folosește."""
    op.execute(
        "ALTER TABLE admin_preferences "
        "ADD COLUMN IF NOT EXISTS email_incidents_and_cancellations boolean "
        "NOT NULL DEFAULT true, "
        "ADD COLUMN IF NOT EXISTS daily_activity_report boolean NOT NULL DEFAULT false"
    )
