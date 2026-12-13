"""Rapoartele lunare trimise pe e-mail administratorilor (KAN-113).

Tabela `monthly_report_emails`: un rând per lună și per administrator, cu
starea trimiterii (`delivery_status`) și reîncercările. SQL-ul este în
`database/alembic/sql/0004_rapoarte_lunare.sql` (aceleași obiecte ca în
`schema.sql`).

Revizia: 0004
Revizia anterioară: 0003
Creată: 2026-12-13
"""

from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0004_rapoarte_lunare.sql"


def upgrade() -> None:
    """Creează tabela, indexul și triggerul."""
    driver_connection = op.get_bind().connection.driver_connection
    driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    """Șterge tabela (se pierde doar istoricul trimiterilor)."""
    op.execute("DROP TABLE monthly_report_emails")
