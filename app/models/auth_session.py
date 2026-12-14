"""Modelul (tabela) `auth_sessions`: sesiunile de autentificare.

O sesiune începe la autentificarea SSO și se încheie la deconectare
(`/auth/logout`), la refolosirea unui token de reînnoire vechi, la suspendarea
contului sau când utilizatorul depășește numărul maxim de sesiuni active.

Token-ul de reînnoire nu se păstrează: doar amprenta lui SHA-256. Token-ul se
schimbă la fiecare `/auth/refresh`; amprenta celui anterior rămâne în
`previous_token_hash`, ca o refolosire să poată fi recunoscută.
"""

from datetime import datetime

from sqlalchemy import CHAR, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import TimestampMixin


class AuthSession(TimestampMixin, Base):
    """O sesiune de autentificare (o autentificare SSO, pe un dispozitiv)."""

    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    refresh_token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True)
    previous_token_hash: Mapped[str | None] = mapped_column(CHAR(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    last_used_at: Mapped[datetime] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_reason: Mapped[str | None] = mapped_column(String(30))

    @property
    def active(self) -> bool:
        """Sesiunea nu a fost încheiată (expirarea se verifică separat)."""
        return self.revoked_at is None
