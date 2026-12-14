"""Tabelele pentru evaluări și sesizări (KAN-107).

* `facility_ratings`: nota (1–5) și comentariul unei rezervări încheiate, cel
  mult o evaluare per rezervare;
* `facility_reports`: sesizările utilizatorilor (descriere, stare, fotografie
  opțională), cu tipul `report_status` (new / in_progress / resolved).

SQL-ul este în `database/alembic/sql/0002_evaluari_sesizari.sql` (aceleași
obiecte ca în `schema.sql`; testul din tests/test_alembic.py verifică asta).

Revizia: 0002
Revizia anterioară: 0001
Creată: 2026-12-13
"""

from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0002_evaluari_sesizari.sql"


def upgrade() -> None:
    """Creează tipul, cele două tabele, indexurile și triggerele."""
    # Mai multe instrucțiuni: trimise direct prin psycopg, în tranzacția migrării.
    driver_connection = op.get_bind().connection.driver_connection
    driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    """Șterge tabelele și tipul. ATENȚIE: se pierd evaluările și sesizările."""
    op.execute("DROP TABLE facility_reports")
    op.execute("DROP TABLE facility_ratings")
    op.execute("DROP TYPE report_status")
