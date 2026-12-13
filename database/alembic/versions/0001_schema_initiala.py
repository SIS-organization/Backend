"""Schema inițială a bazei de date (KAN-15).

Creează toate tipurile, tabelele, indexurile, funcțiile și triggerele din
`database/alembic/sql/0001_schema_initiala.sql` (copia fixă a `schema.sql`).

Siguranță: migrarea rulează DOAR pe o schemă goală. Dacă baza are deja tabele
(creată înainte cu schema.sql / pgAdmin), se oprește cu un mesaj și nu atinge
nimic; o astfel de bază se marchează cu `alembic stamp 0001` (vezi README).
Revenirea (downgrade) nu este permisă: ar șterge toate datele.

Revizia: 0001
Revizia anterioară: niciuna
Creată: 2026-12-11
"""

from collections.abc import Sequence
from pathlib import Path

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0001_schema_initiala.sql"


def _existing_tables() -> list[str]:
    """Tabelele care există deja în schema curentă (fără cea a Alembic)."""
    rows = op.get_bind().exec_driver_sql(
        "SELECT tablename FROM pg_tables "
        "WHERE schemaname = current_schema() AND tablename <> 'alembic_version' "
        "ORDER BY tablename"
    )
    return [row[0] for row in rows]


def upgrade() -> None:
    """Creează schema pe o bază goală; refuză o bază care are deja tabele."""
    existing = _existing_tables()
    if existing:
        raise RuntimeError(
            "Baza de date are deja tabele ("
            + ", ".join(existing[:5])
            + (", ..." if len(existing) > 5 else "")
            + "), create fără Alembic. "
            "Migrarea inițială nu se aplică peste ele, ca să nu se piardă date. "
            "Dacă baza are toate migrările din database/migrations rulate, "
            "marcheaz-o cu: alembic stamp 0001, apoi rulează alembic upgrade head. "
            "Dacă a fost creată cu schema.sql actual: alembic stamp head"
        )
    # Scriptul are mai multe instrucțiuni (și blocuri $$ ... $$), deci se trimite
    # direct prin psycopg, în tranzacția migrării: dacă o instrucțiune eșuează,
    # nu rămâne nimic creat pe jumătate.
    driver_connection = op.get_bind().connection.driver_connection
    driver_connection.execute(SQL_FILE.read_text(encoding="utf-8"))


def downgrade() -> None:
    """Nu se permite: ștergerea schemei inițiale ar șterge toate datele."""
    raise RuntimeError(
        "Revenirea sub schema inițială nu este permisă (ar șterge toate datele). "
        "Pentru o bază nouă, șterge baza și rulează din nou: alembic upgrade head"
    )
