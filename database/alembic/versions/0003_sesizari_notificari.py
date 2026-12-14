"""Valorile noi pentru sesizări (KAN-109).

* `notification_category`: `report_update` (sesizarea utilizatorului și-a
  schimbat starea);
* `audit_event_type`: `report_status_changed` (în jurnalul de acțiuni).

Aceleași valori sunt și în database/schema.sql (la sfârșitul listelor, unde le
pune și `ADD VALUE`).

Revizia: 0003
Revizia anterioară: 0002
Creată: 2026-12-13
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adaugă cele două valori (dacă nu există deja)."""
    op.execute(
        "ALTER TYPE notification_category ADD VALUE IF NOT EXISTS 'report_update'"
    )
    op.execute(
        "ALTER TYPE audit_event_type ADD VALUE IF NOT EXISTS 'report_status_changed'"
    )


def downgrade() -> None:
    """Nimic: PostgreSQL nu poate șterge o valoare dintr-un tip enumerat. Valorile
    rămase nu deranjează (doar codul nou le folosește)."""
