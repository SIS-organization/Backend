"""Modelul (tabela) `monthly_report_emails`: raportul lunar trimis pe e-mail
fiecărui administrator (KAN-113).

Un rând per lună și per administrator (constrângere UNIQUE), deci raportul unei
luni pleacă o singură dată către fiecare, chiar dacă procesul din fundal rulează
de mai multe ori pe zi. Starea folosește aceleași valori ca livrările
notificărilor (`queued` → `sent`, sau `retrying` → `failed` la erori).
"""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import DeliveryStatus, pg_enum
from app.models.mixins import TimestampMixin
from app.models.user import User


class MonthlyReportEmail(TimestampMixin, Base):
    """Trimiterea raportului unei luni către un administrator."""

    __tablename__ = "monthly_report_emails"

    id: Mapped[int] = mapped_column(primary_key=True)
    period_start: Mapped[date] = mapped_column(Date)  # prima zi a lunii raportate
    admin_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    status: Mapped[DeliveryStatus] = mapped_column(
        pg_enum(DeliveryStatus, "delivery_status"), default=DeliveryStatus.QUEUED
    )
    attempts: Mapped[int] = mapped_column(default=0)
    last_error: Mapped[str | None] = mapped_column(String(300))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)

    admin: Mapped[User] = relationship()
