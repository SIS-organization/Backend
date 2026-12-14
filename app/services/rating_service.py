"""KAN-108: evaluarea facilității după o rezervare încheiată.

Reguli:
- doar titularul rezervării o poate evalua (nici administratorul în locul lui);
- doar după ce rezervarea s-a încheiat (ora de sfârșit a trecut) și dacă nu a
  fost anulată;
- cel mult o evaluare per rezervare: `PUT` o creează sau o modifică, `DELETE`
  o retrage;
- nota 1–5 și un comentariu opțional (cel mult 500 de caractere).
Media facilității (o zecimală) apare în catalog (`rating` la fiecare facilitate)
și la `GET /facilities/{id}/ratings`, fără numele autorilor.
"""

from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.time import now_local, to_api
from app.models import Booking, BookingStatus, FacilityRating, User
from app.repositories.booking_repository import BookingRepository
from app.repositories.facility_repository import FacilityRepository
from app.repositories.rating_repository import RatingRepository
from app.schemas.rating import (
    FacilityRatingSummary,
    FacilityReviewOut,
    FacilityReviewPage,
    RatingIn,
    RatingOut,
)


def summary_of(values: tuple[float, int] | None) -> FacilityRatingSummary:
    """Media și numărul evaluărilor (sau „fără evaluări”)."""
    if values is None:
        return FacilityRatingSummary(average=None, count=0)
    average, count = values
    return FacilityRatingSummary(average=average, count=count)


class RatingService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.ratings = RatingRepository(db)
        self.bookings = BookingRepository(db)
        self.facilities = FacilityRepository(db)

    # ---------- evaluarea proprie ----------
    def get(self, user: User, booking_id: int) -> FacilityRating:
        """Evaluarea rezervării proprii (404 RATING_NOT_FOUND dacă nu există)."""
        booking = self._own_booking(user, booking_id)
        rating = self.ratings.get_for_booking(booking.id)
        if rating is None:
            raise NotFoundError(
                "Rezervarea nu are încă o evaluare.", code="RATING_NOT_FOUND"
            )
        return rating

    def save(
        self, user: User, booking_id: int, body: RatingIn
    ) -> tuple[FacilityRating, bool]:
        """Creează sau modifică evaluarea. Întoarce (evaluarea, a fost creată)."""
        booking = self._own_booking(user, booking_id, lock=True)
        self._ensure_finished(booking)
        comment = body.comment or None  # textul gol = fără comentariu
        rating = self.ratings.get_for_booking(booking.id)
        created = rating is None
        if created:
            rating = self.ratings.add(
                FacilityRating(booking_id=booking.id, score=body.score, comment=comment)
            )
        else:
            rating.score, rating.comment = body.score, comment
        self.db.commit()
        self.db.refresh(rating)
        return rating, created

    def delete(self, user: User, booking_id: int) -> None:
        """Retrage evaluarea (404 RATING_NOT_FOUND dacă nu există)."""
        rating = self.get(user, booking_id)
        self.ratings.delete(rating)
        self.db.commit()

    # ---------- la facilitate ----------
    def facility_reviews(
        self, facility_id: int, page: int, page_size: int
    ) -> FacilityReviewPage:
        """Media și evaluările unei facilități, cele mai noi primele."""
        if self.facilities.get(facility_id) is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        items, total = self.ratings.list_for_facility(facility_id, page, page_size)
        summary = summary_of(self.ratings.summaries([facility_id]).get(facility_id))
        return FacilityReviewPage(
            summary=summary,
            items=[
                FacilityReviewOut(
                    score=r.score, comment=r.comment, created_at=r.created_at
                )
                for r in items
            ],
            page=page,
            page_size=page_size,
            total_items=total,
            total_pages=-(-total // page_size),
        )

    @staticmethod
    def present(rating: FacilityRating) -> RatingOut:
        return RatingOut(
            booking_id=rating.booking_id,
            facility_id=rating.booking.facility_id,
            score=rating.score,
            comment=rating.comment,
            created_at=rating.created_at,
            updated_at=rating.updated_at,
        )

    # ---------- reguli ----------
    def _own_booking(self, user: User, booking_id: int, lock: bool = False) -> Booking:
        """Rezervarea utilizatorului (404 dacă nu există, 403 dacă e a altcuiva).
        Cu `lock`, blocată până la commit: două salvări simultane nu creează
        două evaluări (iar constrângerea din bază le oprește oricum)."""
        booking = (
            self.bookings.get_for_update(booking_id)
            if lock
            else self.bookings.get(booking_id)
        )
        if booking is None:
            raise NotFoundError(f"Rezervarea {booking_id} nu există.")
        if booking.user_id != user.id:
            raise ForbiddenError("Poți evalua doar rezervările tale.")
        return booking

    @staticmethod
    def _ensure_finished(booking: Booking) -> None:
        if booking.status == BookingStatus.CANCELLED:
            raise ConflictError(
                "Rezervarea a fost anulată, deci nu poate fi evaluată.",
                code="BOOKING_CANCELLED",
            )
        if booking.end_time > now_local():
            raise ConflictError(
                "Poți evalua facilitatea după ce rezervarea s-a încheiat.",
                code="BOOKING_NOT_FINISHED",
                extensions={"endTime": to_api(booking.end_time).isoformat()},
            )
