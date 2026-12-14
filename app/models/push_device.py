"""Modelul (tabela) `push_devices`: dispozitivele pentru notificări push.

Un rând = un dispozitiv (browser, telefon Android sau iOS) înregistrat de
utilizator prin `POST /users/me/push-devices`. `token` este identificatorul dat
de serviciul de push și este necesar la trimitere; unicitatea se verifică pe
amprenta lui SHA-256 (`token_hash`).
"""

from datetime import datetime

from sqlalchemy import CHAR, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import TimestampMixin


class PushDevice(TimestampMixin, Base):
    """Un dispozitiv înregistrat pentru notificări push."""

    __tablename__ = "push_devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    token: Mapped[str] = mapped_column(String(4096))
    token_hash: Mapped[str] = mapped_column(CHAR(64), unique=True)
    platform: Mapped[str] = mapped_column(String(10))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime)
