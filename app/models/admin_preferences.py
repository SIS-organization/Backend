"""Modelul (tabela) `admin_preferences`: preferințele unui administrator (KAN-83)."""

from sqlalchemy import ForeignKey, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import TimestampMixin

# Valorile pentru un administrator care nu și-a salvat încă preferințele
# (aceleași ca valorile implicite din DB).
DEFAULT_ADMIN_PREFERENCES = {
    "email_incidents_and_cancellations": True,
    "in_app_notifications": True,
    "daily_activity_report": False,
}


class AdminPreferences(TimestampMixin, Base):
    """Alertele operaționale alese de un administrator („Cont și preferințe”).

    Un rând per administrator, creat la prima salvare.
    """

    __tablename__ = "admin_preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Alertele pe e-mail pentru incidente și anulări.
    email_incidents_and_cancellations: Mapped[bool] = mapped_column(
        server_default=text("true")
    )
    # Notificările în platformă.
    in_app_notifications: Mapped[bool] = mapped_column(server_default=text("true"))
    # Raportul zilnic de activitate.
    daily_activity_report: Mapped[bool] = mapped_column(server_default=text("false"))
