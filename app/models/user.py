"""Modelul (tabela) `users`."""

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import AccessStatus, UserRole, pg_enum
from app.models.mixins import TimestampMixin


class User(TimestampMixin, Base):
    """Un utilizator al aplicației."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(100), unique=True)
    first_name: Mapped[str] = mapped_column(String(50))
    last_name: Mapped[str] = mapped_column(String(50))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[UserRole] = mapped_column(pg_enum(UserRole, "user_role"))
    # KAN-81: un cont suspendat nu se mai poate autentifica și nu mai poate
    # folosi niciun endpoint (403 ACCOUNT_SUSPENDED).
    access_status: Mapped[AccessStatus] = mapped_column(
        pg_enum(AccessStatus, "access_status"), default=AccessStatus.ACTIVE
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    # Autentificarea cu parolă: încercările greșite consecutive și blocarea
    # temporară după prea multe (vezi app/services/password_auth_service.py).
    failed_login_attempts: Mapped[int] = mapped_column(default=0)
    login_locked_until: Mapped[datetime | None] = mapped_column(DateTime, default=None)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"
