"""Modelul (tabela) `notification_preferences`: canalele alese de un utilizator
pentru notificările lui (KAN-52; Swagger: NotificationPreferences).

Un rând per utilizator, creat la prima salvare; fără rând = valorile implicite
(e-mail pornit pentru toate categoriile).
"""

from sqlalchemy import ForeignKey, String, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.mixins import TimestampMixin


class NotificationPreferences(TimestampMixin, Base):
    """E-mailul pornit / oprit, global și pe categorii.

    Notificările în aplicație nu pot fi oprite (centrul de notificări păstrează
    istoricul), iar incidentele urgente pleacă mereu și pe e-mail.
    """

    __tablename__ = "notification_preferences"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Comutatorul general al e-mailului.
    email_enabled: Mapped[bool] = mapped_column(server_default=text("true"))
    # Categoriile (valori din `NotificationCategory`) pentru care e-mailul e oprit.
    email_muted_categories: Mapped[list[str]] = mapped_column(
        ARRAY(String(40)), server_default=text("'{}'")
    )
