"""Acces la tabela `admin_preferences` (KAN-83)."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import AdminPreferences


class AdminPreferencesRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, user_id: int) -> AdminPreferences | None:
        """Preferințele salvate ale administratorului (sau `None`)."""
        return self.db.get(AdminPreferences, user_id)

    def get_or_create_for_update(self, user_id: int) -> AdminPreferences:
        """Rândul administratorului, creat cu valorile implicite dacă lipsește,
        blocat până la commit. `ON CONFLICT DO NOTHING`: două salvări simultane
        nu pot crea două rânduri (și nu dau eroare); a doua așteaptă blocarea."""
        self.db.execute(
            insert(AdminPreferences)
            .values(user_id=user_id)
            .on_conflict_do_nothing(index_elements=[AdminPreferences.user_id])
        )
        return self.db.scalars(
            select(AdminPreferences)
            .where(AdminPreferences.user_id == user_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()
