"""Modelul (tabela) `notification_deliveries`: livrarea alertelor pe canale externe.

O notificare din aplicație (`notifications`) poate fi trimisă și pe SMS, e-mail sau
push (canalele alese la blocarea unei facilități). Pentru fiecare canal există un
rând aici, cu starea livrării, numărul de încercări, ultima eroare și momentul
următoarei încercări automate (KAN-84).
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import DeliveryStatus, pg_enum
from app.models.mixins import TimestampMixin
from app.models.notification import Notification


class NotificationDelivery(TimestampMixin, Base):
    """Livrarea unei notificări pe un canal (sms / email / push)."""

    __tablename__ = "notification_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    notification_id: Mapped[int] = mapped_column(
        ForeignKey("notifications.id", ondelete="CASCADE")
    )
    channel: Mapped[str] = mapped_column(String(10))
    status: Mapped[DeliveryStatus] = mapped_column(
        pg_enum(DeliveryStatus, "delivery_status")
    )
    # Codul afișat administratorului (rezervarea „USV-…” sau intervenția „INC-…”).
    reference: Mapped[str | None] = mapped_column(String(50))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(300))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)

    # Notificarea livrată (destinatarul, textul, facilitatea / rezervarea legate).
    notification: Mapped[Notification] = relationship(lazy="joined")
