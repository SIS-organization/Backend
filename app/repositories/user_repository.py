"""Acces la tabela `users`."""

from dataclasses import dataclass

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.search import like_pattern, searchable
from app.models import AccessStatus, User, UserRole


@dataclass(frozen=True)
class AdminUserFilters:
    """Filtrele din `GET /admin/users` (toate opționale)."""

    q: str | None = None  # nume sau e-mail
    role: UserRole | None = None
    access_status: AccessStatus | None = None


class UserRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_by_email(self, email: str) -> User | None:
        """Caută după e-mail, fără diferență între litere mari și mici."""
        query = select(User).where(func.lower(User.email) == email.strip().lower())
        return self.db.scalars(query).first()

    def add(self, user: User) -> None:
        self.db.add(user)

    def get(self, user_id: int) -> User | None:
        return self.db.get(User, user_id)

    def get_for_update(self, user_id: int) -> User | None:
        """Utilizatorul, blocat până la commit (schimbările simultane se așteaptă)."""
        return self.db.scalar(select(User).where(User.id == user_id).with_for_update())

    # ---------- directorul administratorului (KAN-81) ----------
    def list_admin(
        self, filters: AdminUserFilters, page: int, page_size: int
    ) -> tuple[list[User], int]:
        """O pagină din director, în ordinea numelui. Returnează (elemente, total)."""
        query = self._admin_query(filters)
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            self._ordered(query).offset((page - 1) * page_size).limit(page_size)
        ).all()
        return list(items), total or 0

    def list_all(self, limit: int) -> list[User]:
        """Toți utilizatorii (pentru export), cel mult `limit`."""
        return list(self.db.scalars(self._ordered(select(User)).limit(limit)).all())

    def count_by_role(self) -> dict[UserRole, int]:
        """Câte conturi are fiecare rol (pentru cardurile din director)."""
        rows = self.db.execute(
            select(User.role, func.count()).group_by(User.role)
        ).all()
        return {role: n for role, n in rows}

    @staticmethod
    def _admin_query(f: AdminUserFilters) -> Select:
        query = select(User)
        if f.role is not None:
            query = query.where(User.role == f.role)
        if f.access_status is not None:
            query = query.where(User.access_status == f.access_status)
        if f.q:
            pattern = like_pattern(f.q)
            name = searchable(func.concat(User.first_name, " ", User.last_name))
            query = query.where(
                name.like(pattern, escape="\\")
                | searchable(User.email).like(pattern, escape="\\")
            )
        return query

    @staticmethod
    def _ordered(query: Select) -> Select:
        return query.order_by(User.first_name, User.last_name, User.id)
