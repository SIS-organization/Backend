"""Sesiunile de autentificare: reînnoirea token-ului și deconectarea.

Tabela `auth_sessions`: o sesiune per autentificare SSO, cu amprenta token-ului
de reînnoire (rotit la fiecare `/auth/refresh`) și momentul încheierii
(`/auth/logout`, refolosirea unui token vechi, suspendarea contului). SQL-ul este
în `database/alembic/sql/0006_sesiuni_autentificare.sql` (aceleași obiecte ca în
`schema.sql`).

Revizia: 0006
Revizia anterioară: 0005
Creată: 2026-12-14
"""

from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_FILE = (
    Path(__file__).resolve().parent.parent / "sql" / "0006_sesiuni_autentificare.sql"
)


def upgrade() -> None:
    """Creează tabela, indexurile și triggerul."""
    driver_connection = op.get_bind().connection.driver_connection
    driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    """Șterge tabela: toate sesiunile se încheie (utilizatorii se autentifică din nou).

    `push_devices` exista doar într-o variantă anterioară a acestei migrări (scoasă
    înainte de publicare); dacă a fost aplicată local, tabela se șterge și ea.
    """
    op.execute("DROP TABLE IF EXISTS push_devices")
    op.execute("DROP TABLE auth_sessions")
