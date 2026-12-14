"""Facilitățile: listă și disponibilitate (doar citire).

Sporturile, dotările și programul vin din rândul facilității (KAN-82).
"""

import datetime as dt
import math
import unicodedata

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError, NotFoundError
from app.core.time import now_local
from app.models import BlockedSlot, BlockReason, Booking, Facility, User
from app.repositories.blocked_slot_repository import BlockedSlotRepository
from app.repositories.booking_repository import BookingRepository
from app.repositories.facility_repository import FacilityRepository
from app.repositories.rating_repository import RatingRepository
from app.repositories.waitlist_repository import WaitlistRepository
from app.schemas.availability import (
    AvailabilityOut,
    DayAvailability,
    SlotCell,
    SlotStatus,
)
from app.schemas.facility import (
    Amenity,
    FacilityOut,
    FacilityPage,
    FacilityPricing,
    FacilityStatus,
    Sport,
    TimeSlot,
)
from app.services.facility_catalog import (
    AMENITY_LABELS,
    SPORT_LABELS,
    AmenityCode,
    SportCode,
    known_amenities,
    known_sports,
)
from app.services.rating_service import summary_of

MAX_RANGE_DAYS = 14
NEXT_FREE_LOOKAHEAD_DAYS = 14
_MAINTENANCE_REASONS = {
    BlockReason.MAINTENANCE,
    BlockReason.REPAIR,
    BlockReason.CLEANING,
}


def _fold(text: str) -> str:
    """Text fără diacritice și litere mici (pentru căutare: „inot" găsește „Înot")."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


class FacilityService:
    def __init__(self, db: Session) -> None:
        self.facilities = FacilityRepository(db)
        self.bookings = BookingRepository(db)
        self.blocked_slots = BlockedSlotRepository(db)
        self.waitlist = WaitlistRepository(db)
        self.ratings = RatingRepository(db)
        self.settings = get_settings()
        # Mediile evaluărilor, citite o singură dată pentru tot catalogul (KAN-108).
        self._rating_summaries: dict[int, tuple[float, int]] | None = None

    # ---------- listă ----------
    def list_page(
        self,
        *,
        q: str | None,
        sport: SportCode | None,
        amenities: list[AmenityCode],
        on_date: dt.date | None,
        include_unavailable: bool,
        page: int,
        page_size: int,
    ) -> FacilityPage:
        now = now_local()
        matching: list[FacilityOut] = []
        for facility in self.facilities.list_all():
            if sport is not None and sport.value not in facility.sports:
                continue
            if not {a.value for a in amenities} <= set(facility.amenities):
                continue
            if q and not self._matches_text(q, facility):
                continue
            out = self._to_out(facility, now, on_date)
            if not include_unavailable and out.status != FacilityStatus.OPERATIONAL:
                continue
            matching.append(out)

        total = len(matching)
        start = (page - 1) * page_size
        return FacilityPage(
            items=matching[start : start + page_size],
            page=page,
            page_size=page_size,
            total_items=total,
            total_pages=math.ceil(total / page_size),
        )

    # ---------- detaliile ----------
    def get_one(self, facility_id: int) -> FacilityOut:
        """O facilitate (și una dezactivată, cu starea `closed`, ca în catalog);
        404 dacă nu există."""
        facility = self.facilities.get(facility_id)
        if facility is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        return self._to_out(facility, now_local(), None)

    @staticmethod
    def _matches_text(query: str, facility: Facility) -> bool:
        """Căutarea după numele facilității sau al unui sport (fără diacritice)."""
        needle = _fold(query.strip())
        haystack = [facility.name] + [
            SPORT_LABELS[s] for s in known_sports(facility.sports)
        ]
        return any(needle in _fold(text) for text in haystack)

    def present(self, facility: Facility) -> FacilityOut:
        """Facilitatea în forma `Facility` din Swagger, la momentul curent
        (folosită și de administrare, după creare / editare)."""
        return self._to_out(facility, now_local(), None)

    def _to_out(
        self, facility: Facility, now: dt.datetime, on_date: dt.date | None
    ) -> FacilityOut:
        """Facilitatea pentru API: datele din rând + starea și primul loc liber."""
        s = self.settings
        status, note = self._current_status(facility, now)
        return FacilityOut(
            id=facility.id,
            name=facility.name,
            campus=facility.location,
            description=facility.description or "",
            image_url=facility.image_url,
            sports=[
                Sport(code=c.value, label=SPORT_LABELS[c])
                for c in known_sports(facility.sports)
            ],
            amenities=[
                Amenity(code=c.value, label=AMENITY_LABELS[c])
                for c in known_amenities(facility.amenities)
            ],
            status=status,
            status_note=note,
            opening_time=f"{facility.opening_time:%H:%M}",
            closing_time=f"{facility.closing_time:%H:%M}",
            slot_duration_minutes=s.slot_minutes,
            timezone=s.timezone,
            next_free_slot=self._next_free_slot(facility, now, on_date),
            pricing=FacilityPricing(
                full_price=facility.full_price, reduced_price=facility.reduced_price
            ),
            type=facility.type,
            capacity=facility.capacity,
            rating=summary_of(self._rating_summary(facility.id)),
        )

    def _rating_summary(self, facility_id: int) -> tuple[float, int] | None:
        """Media evaluărilor facilității (o singură interogare pe cerere)."""
        if self._rating_summaries is None:
            self._rating_summaries = self.ratings.summaries()
        return self._rating_summaries.get(facility_id)

    def _current_status(
        self, facility: Facility, now: dt.datetime
    ) -> tuple[FacilityStatus, str | None]:
        if not facility.is_active:
            return FacilityStatus.CLOSED, None
        block = self.blocked_slots.find_overlapping(
            facility.id, now, now + dt.timedelta(minutes=1)
        )
        if block is None:
            return FacilityStatus.OPERATIONAL, None
        note = f"Astăzi {block.start_time:%H:%M}–{block.end_time:%H:%M}"
        if block.start_time.date() != block.end_time.date():
            note = f"Până la {block.end_time:%d.%m %H:%M}"
        if block.reason in _MAINTENANCE_REASONS:
            return FacilityStatus.UNDER_MAINTENANCE, note
        return FacilityStatus.UNIVERSITY_ACTIVITY, note

    def _next_free_slot(
        self, facility: Facility, now: dt.datetime, on_date: dt.date | None
    ) -> TimeSlot | None:
        """Primul interval liber, începând de azi sau de la data cerută (cardul
        facilității din catalog)."""
        slots = self._free_slots(facility, now, on_date, limit=1)
        return slots[0] if slots else None

    def _free_slots(
        self,
        facility: Facility,
        now: dt.datetime,
        on_date: dt.date | None,
        limit: int,
        user_id: int | None = None,
    ) -> list[TimeSlot]:
        """Primele `limit` intervale libere, în ordine cronologică, în următoarele
        `NEXT_FREE_LOOKAHEAD_DAYS` zile. Un interval este liber dacă nu a trecut,
        nu este blocat (curs, eveniment, mentenanță) și mai are locuri (bazinul are
        4 culoare). Cu `user_id`, sunt sărite intervalele în care utilizatorul are
        deja o rezervare la această facilitate (nu le-ar putea rezerva din nou)."""
        if not facility.is_active:
            return []
        first_day = max(on_date, now.date()) if on_date else now.date()
        range_start = dt.datetime.combine(first_day, dt.time.min)
        range_end = range_start + dt.timedelta(days=NEXT_FREE_LOOKAHEAD_DAYS)
        bookings = self.bookings.list_active_overlapping(
            facility.id, range_start, range_end
        )
        blocked = self.blocked_slots.list_overlapping(
            facility.id, range_start, range_end
        )
        mine = [b for b in bookings if user_id is not None and b.user_id == user_id]
        step = dt.timedelta(minutes=self.settings.slot_minutes)
        found: list[TimeSlot] = []
        for offset in range(NEXT_FREE_LOOKAHEAD_DAYS):
            day = first_day + dt.timedelta(days=offset)
            for start in self._slot_starts(facility, day):
                end = start + step
                status, _, _ = self._slot_state(
                    facility, bookings, blocked, start, end, now
                )
                if status is not SlotStatus.FREE:
                    continue
                if any(b.start_time < end and b.end_time > start for b in mine):
                    continue
                found.append(TimeSlot(start_time=start, end_time=end))
                if len(found) == limit:
                    return found
        return found

    def next_free_slots(
        self, user: User, facility_id: int, limit: int
    ) -> list[TimeSlot]:
        """KAN-27: `GET /facilities/{id}/next-free-slots` – următoarele intervale pe
        care utilizatorul curent le poate rezerva (listă goală dacă nu sunt)."""
        facility = self.facilities.get(facility_id)
        if facility is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        return self._free_slots(facility, now_local(), None, limit, user.id)

    # ---------- disponibilitate ----------
    def availability(
        self,
        user: User,
        facility_id: int,
        date_from: dt.date | None = None,
        date_to: dt.date | None = None,
    ) -> AvailabilityOut:
        """Starea fiecărui interval orar, între două date (inclusiv)."""
        now = now_local()
        date_from = date_from or now.date()
        date_to = date_to or date_from + dt.timedelta(days=6)
        if date_to < date_from:
            raise AppError(
                "Data `to` nu poate fi înaintea datei `from`.", code="VALIDATION_ERROR"
            )
        if (date_to - date_from).days + 1 > MAX_RANGE_DAYS:
            raise AppError(
                f"Intervalul poate avea cel mult {MAX_RANGE_DAYS} zile.",
                code="VALIDATION_ERROR",
            )

        facility = self.facilities.get(facility_id)
        if facility is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")

        range_start = dt.datetime.combine(date_from, dt.time.min)
        range_end = dt.datetime.combine(date_to + dt.timedelta(days=1), dt.time.min)
        bookings = self.bookings.list_active_overlapping(
            facility_id, range_start, range_end
        )
        blocked = self.blocked_slots.list_overlapping(
            facility_id, range_start, range_end
        )
        mine = [b for b in bookings if b.user_id == user.id]
        waiting = self.waitlist.count_open_by_slot(facility_id, range_start, range_end)

        s = self.settings
        step = dt.timedelta(minutes=s.slot_minutes)
        days: list[DayAvailability] = []
        day = date_from
        while day <= date_to:
            cells = []
            for start in self._slot_starts(facility, day):
                end = start + step
                status, free, label = self._slot_state(
                    facility, bookings, blocked, start, end, now
                )
                cells.append(
                    SlotCell(
                        start_time=start,
                        end_time=end,
                        status=status,
                        label=label,
                        bookable=status is SlotStatus.FREE,
                        booked_by_me=any(
                            b.start_time < end and b.end_time > start for b in mine
                        ),
                        # Lista de așteptare: doar pentru intervale ocupate de
                        # rezervări (nu blocate, trecute sau libere).
                        waitlist_available=status is SlotStatus.BOOKED,
                        waitlist_count=waiting.get(start, 0),
                        capacity=facility.capacity,
                        free_spots=free,
                    )
                )
            days.append(
                DayAvailability(
                    date=day,
                    is_today=day == now.date(),
                    open=f"{facility.opening_time:%H:%M}",
                    close=f"{facility.closing_time:%H:%M}",
                    slots=cells,
                )
            )
            day += dt.timedelta(days=1)

        return AvailabilityOut(
            facility_id=facility.id,
            timezone=s.timezone,
            from_date=date_from,
            to_date=date_to,
            generated_at=now,
            days=days,
        )

    def _slot_starts(self, facility: Facility, day: dt.date) -> list[dt.datetime]:
        """Orele de început dintr-o zi, conform programului facilității."""
        step = dt.timedelta(minutes=self.settings.slot_minutes)
        current = dt.datetime.combine(day, facility.opening_time)
        closing = dt.datetime.combine(day, facility.closing_time)
        starts = []
        while current + step <= closing:
            starts.append(current)
            current += step
        return starts

    @staticmethod
    def _slot_state(
        facility: Facility,
        bookings: list[Booking],
        blocked: list[BlockedSlot],
        start: dt.datetime,
        end: dt.datetime,
        now: dt.datetime,
    ) -> tuple[SlotStatus, int, str | None]:
        """(stare, locuri libere, etichetă) pentru un interval."""
        if start < now:
            return SlotStatus.PAST, 0, None
        if not facility.is_active:
            return SlotStatus.CLOSED, 0, "Închis"
        for block in blocked:
            if block.start_time < end and block.end_time > start:
                if block.reason in _MAINTENANCE_REASONS:
                    return SlotStatus.MAINTENANCE, 0, "Mentenanță"
                if block.reason is BlockReason.UNIVERSITY_COURSE:
                    return SlotStatus.UNIVERSITY_COURSE, 0, "Curs USV"
                return SlotStatus.UNIVERSITY_EVENT, 0, "Eveniment USV"
        taken = sum(1 for b in bookings if b.start_time < end and b.end_time > start)
        free = max(facility.capacity - taken, 0)
        if free > 0:
            return SlotStatus.FREE, free, None
        return SlotStatus.BOOKED, 0, "Rezervat"
