"""Interogările raportului de activitate (KAN-83): doar numărători agregate,
fără date personale."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.models import Booking, BookingStatus, Incident


@dataclass(frozen=True)
class BookingCounts:
    """Rezervările unei facilități dintr-o perioadă, pe stări."""

    upcoming: int = 0  # active, neîncheiate (inclusiv cele în desfășurare)
    completed: int = 0  # încheiate (confirmate al căror interval a trecut)
    cancelled: int = 0

    @property
    def total(self) -> int:
        """Toate rezervările înregistrate (viitoare + finalizate + anulate)."""
        return self.upcoming + self.completed + self.cancelled


@dataclass(frozen=True)
class MaintenanceCounts:
    """Închiderile de mentenanță dintr-o perioadă și efectele lor."""

    closures: int = 0
    bookings_cancelled: int = 0
    quotas_refunded: int = 0
    users_notified: int = 0


class ReportRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def booking_counts(
        self,
        start: datetime,
        end: datetime,
        now: datetime,
        facility_id: int | None = None,
    ) -> dict[int, BookingCounts]:
        """Pe facilitate: rezervările care încep în [start, end), pe stări.

        O rezervare confirmată al cărei interval s-a încheiat contează ca
        finalizată (ca în fila „Istoric” a administratorului).
        """
        active = Booking.status == BookingStatus.CONFIRMED
        query = (
            select(
                Booking.facility_id,
                func.count().filter(and_(active, Booking.end_time > now)),
                func.count().filter(
                    or_(
                        Booking.status == BookingStatus.COMPLETED,
                        and_(active, Booking.end_time <= now),
                    )
                ),
                func.count().filter(Booking.status == BookingStatus.CANCELLED),
            )
            .where(Booking.start_time >= start, Booking.start_time < end)
            .group_by(Booking.facility_id)
        )
        if facility_id is not None:
            query = query.where(Booking.facility_id == facility_id)
        return {
            row_facility: BookingCounts(upcoming, completed, cancelled)
            for row_facility, upcoming, completed, cancelled in self.db.execute(query)
        }

    def maintenance_counts(
        self, start: datetime, end: datetime, facility_id: int | None = None
    ) -> MaintenanceCounts:
        """Închiderile care încep în [start, end), cu contoarele salvate la
        confirmare (rezervări anulate, cote restituite, utilizatori anunțați)."""
        query = select(
            func.count(),
            func.coalesce(func.sum(Incident.affected_bookings), 0),
            func.coalesce(func.sum(Incident.quotas_refunded), 0),
            func.coalesce(func.sum(Incident.notified_users), 0),
        ).where(Incident.start_time >= start, Incident.start_time < end)
        if facility_id is not None:
            query = query.where(Incident.facility_id == facility_id)
        closures, cancelled, refunded, notified = self.db.execute(query).one()
        return MaintenanceCounts(
            int(closures), int(cancelled), int(refunded), int(notified)
        )
