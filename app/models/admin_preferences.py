"""Modelul (tabela) `admin_preferences`: preferințele unui administrator (KAN-83)."""

from sqlalchemy import ForeignKey, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import TimestampMixin

# Valorile pentru un administrator care nu și-a salvat încă preferințele
# (aceleași ca valorile implicite din DB).
DEFAULT_ADMIN_PREFERENCES = {
    "in_app_notifications": True,
}


class AdminPreferences(TimestampMixin, Base):
    """Preferințele contului de administrator („Preferințe” din meniul contului).

    Un rând per administrator, creat la prima salvare. Opțiunile pe e-mail
    (alerte pentru incidente și raportul zilnic) au fost scoase (migrarea 0005):
    administratorii primesc doar notificări în aplicație.
    """

    __tablename__ = "admin_preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Notificările în platformă (clopoțelul din zona de administrare).
    in_app_notifications: Mapped[bool] = mapped_column(server_default=text("true"))
