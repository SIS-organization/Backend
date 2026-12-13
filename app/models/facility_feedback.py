"""Modelele (tabelele) `facility_ratings` și `facility_reports` (KAN-107).

* `FacilityRating`: evaluarea (1–5 și comentariu) unei rezervări încheiate;
  utilizatorul și facilitatea se iau din rezervare.
* `FacilityReport`: o sesizare despre o facilitate („plasă ruptă”), cu stare și
  fotografie opțională.

Regulile de bază sunt și în baza de date (constrângeri): o evaluare per
rezervare, nota între 1 și 5, descrierea de cel puțin 10 caractere, fotografia
JPEG / PNG / WebP de cel mult 2 MB, `resolved_at` completat doar la „rezolvată”.
"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, LargeBinary, SmallInteger, String
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from app.core.database import Base
from app.models.booking import Booking
from app.models.enums import ReportStatus, pg_enum
from app.models.facility import Facility
from app.models.mixins import TimestampMixin
from app.models.user import User

# Limitele fotografiei unei sesizări (aceleași ca în constrângerile din SQL).
PHOTO_MAX_BYTES = 2 * 1024 * 1024
PHOTO_CONTENT_TYPES = ("image/jpeg", "image/png", "image/webp")


class FacilityRating(TimestampMixin, Base):
    """Evaluarea unei rezervări (cel mult una per rezervare)."""

    __tablename__ = "facility_ratings"

    id: Mapped[int] = mapped_column(primary_key=True)
    booking_id: Mapped[int] = mapped_column(
        ForeignKey("bookings.id", ondelete="CASCADE"), unique=True
    )
    score: Mapped[int] = mapped_column(SmallInteger)  # 1–5
    comment: Mapped[str | None] = mapped_column(String(500))

    booking: Mapped[Booking] = relationship()


class FacilityReport(TimestampMixin, Base):
    """O sesizare despre o facilitate."""

    __tablename__ = "facility_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    facility_id: Mapped[int] = mapped_column(ForeignKey("facilities.id"))
    booking_id: Mapped[int | None] = mapped_column(
        ForeignKey("bookings.id", ondelete="SET NULL")
    )
    description: Mapped[str] = mapped_column(String(1000))
    status: Mapped[ReportStatus] = mapped_column(
        pg_enum(ReportStatus, "report_status"), default=ReportStatus.NEW
    )
    # Fotografia se citește doar la cerere (nu încarcă listele cu megabytes).
    photo: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    photo_content_type: Mapped[str | None] = mapped_column(String(20))
    admin_note: Mapped[str | None] = mapped_column(String(500))
    resolved_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime)

    user: Mapped[User] = relationship(foreign_keys=[user_id])
    facility: Mapped[Facility] = relationship()
    booking: Mapped[Booking | None] = relationship()
