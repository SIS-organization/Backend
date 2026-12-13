"""Acces la tabela `facility_ratings` (KAN-108)."""

from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Booking, FacilityRating


class RatingRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_for_booking(self, booking_id: int) -> FacilityRating | None:
        return self.db.scalar(
            select(FacilityRating).where(FacilityRating.booking_id == booking_id)
        )

    def add(self, rating: FacilityRating) -> FacilityRating:
        self.db.add(rating)
        self.db.flush()
        return rating

    def delete(self, rating: FacilityRating) -> None:
        self.db.delete(rating)

    def summaries(
        self, facility_ids: Iterable[int] | None = None
    ) -> dict[int, tuple[float, int]]:
        """Media (o zecimală) și numărul evaluărilor, pe facilitate.

        Facilitățile fără evaluări lipsesc din rezultat. Fără `facility_ids`:
        toate facilitățile (o singură interogare pentru tot catalogul).
        """
        query = (
            select(
                Booking.facility_id,
                func.round(func.avg(FacilityRating.score), 1),
                func.count(FacilityRating.id),
            )
            .join(Booking, Booking.id == FacilityRating.booking_id)
            .group_by(Booking.facility_id)
        )
        if facility_ids is not None:
            query = query.where(Booking.facility_id.in_(list(facility_ids)))
        return {
            facility_id: (float(average), count)
            for facility_id, average, count in self.db.execute(query)
        }

    def list_for_facility(
        self, facility_id: int, page: int, page_size: int
    ) -> tuple[list[FacilityRating], int]:
        """Evaluările unei facilități, cele mai noi primele. (elemente, total)."""
        query = (
            select(FacilityRating)
            .join(Booking, Booking.id == FacilityRating.booking_id)
            .where(Booking.facility_id == facility_id)
        )
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            query.order_by(FacilityRating.created_at.desc(), FacilityRating.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(items), total or 0
