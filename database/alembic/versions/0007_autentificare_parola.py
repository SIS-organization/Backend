"""Autentificarea cu e-mail și parolă pentru conturile USV: blocarea temporară.

Tabela `users` primește:

* `failed_login_attempts` – încercările greșite consecutive de autentificare cu
  parolă (se resetează la o autentificare reușită);
* `login_locked_until` – până când autentificarea cu parolă este blocată după
  prea multe încercări greșite (apărare contra ghicirii parolei).

Parola în sine se păstrează în coloana existentă `password_hash` (hash scrypt).
Aceleași coloane sunt și în database/schema.sql, la sfârșitul tabelei.

Revizia: 0007
Revizia anterioară: 0006
Creată: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Adaugă cele două coloane (conturile existente pornesc fără încercări greșite)."""
    op.execute(
        "ALTER TABLE users "
        "ADD COLUMN failed_login_attempts integer NOT NULL DEFAULT 0, "
        "ADD COLUMN login_locked_until timestamp, "
        "ADD CONSTRAINT ck_users_failed_logins CHECK (failed_login_attempts >= 0)"
    )


def downgrade() -> None:
    """Șterge coloanele; parolele din `password_hash` rămân."""
    op.execute(
        "ALTER TABLE users "
        "DROP CONSTRAINT ck_users_failed_logins, "
        "DROP COLUMN login_locked_until, "
        "DROP COLUMN failed_login_attempts"
    )
