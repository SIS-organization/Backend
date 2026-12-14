"""Modelele (tabelele) `payments` și `refunds`: plata unei rezervări și rambursările ei.

Sumele sunt `Decimal` (lei, 2 zecimale), niciodată `float`, ca să nu apară erori de
rotunjire la totaluri. Datele cardului nu se păstrează: doar marca și ultimele 4 cifre.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.booking import Booking
from app.models.enums import (
    CancellationSource,
    PaymentStatus,
    PriceTier,
    RefundStatus,
    pg_enum,
)
from app.models.mixins import NOW_LOCAL, TimestampMixin
from app.models.user import User


class Payment(TimestampMixin, Base):
    """Plata unei rezervări (cel mult una per rezervare)."""

    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(ForeignKey("bookings.id"), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    currency: Mapped[str] = mapped_column(String(3), default="RON")
    price_tier: Mapped[PriceTier] = mapped_column(pg_enum(PriceTier, "price_tier"))
    status: Mapped[PaymentStatus] = mapped_column(
        pg_enum(PaymentStatus, "payment_status"), default=PaymentStatus.PENDING
    )
    method: Mapped[str] = mapped_column(String(10), default="card")
    card_brand: Mapped[str | None] = mapped_column(String(20))
    card_last4: Mapped[str | None] = mapped_column(String(4))
    failure_code: Mapped[str | None] = mapped_column(String(50))
    failure_message: Mapped[str | None] = mapped_column(String(200))
    attempts: Mapped[int] = mapped_column(default=0)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime)
    refunded_amount: Mapped[Decimal] = mapped_column(Numeric(8, 2), default=Decimal(0))
    receipt_number: Mapped[str | None] = mapped_column(String(20), unique=True)
    # Antetul `Idempotency-Key` al plății reușite: același key retrimis întoarce
    # plata, fără o a doua încasare.
    idempotency_key: Mapped[str | None] = mapped_column(String(100))

    booking: Mapped[Booking] = relationship()
    user: Mapped[User] = relationship()
    refunds: Mapped[list["Refund"]] = relationship(
        back_populates="payment", order_by="Refund.id"
    )


class Refund(Base):
    """O rambursare (mereu integrală) a unei plăți."""

    __tablename__ = "refunds"

    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    # Cine a cerut-o: utilizatorul, administratorul, mentenanța, o activitate USV.
    initiated_by: Mapped[CancellationSource] = mapped_column(
        pg_enum(CancellationSource, "cancellation_source")
    )
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    reason: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[RefundStatus] = mapped_column(
        pg_enum(RefundStatus, "refund_status"), default=RefundStatus.PENDING
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=NOW_LOCAL)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime)

    payment: Mapped[Payment] = relationship(back_populates="refunds")
