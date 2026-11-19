"""Facilitățile: listă și disponibilitate (doar citire)."""

import datetime as dt

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError, NotFoundError
from app.core.time import now_local
from app.models import BlockReason, Booking, Facility
from app.repositories.blocked_slot_repository import BlockedSlotRepository
from app.repositories.booking_repository import BookingRepository
from app.repositories.facility_repository import FacilityRepository
from app.schemas.availability import AvailabilitySlot, SlotStatus

MAX_RANGE_DAYS = 31
_MAINTENANCE_REASONS = {
    BlockReason.MAINTENANCE,
    BlockReason.REPAIR,
    BlockReason.CLEANING,
}


class FacilityService:
    def __init__(self, db: Session) -> None:
        self.facilities = FacilityRepository(db)
        self.bookings = BookingRepository(db)
        self.blocked_slots = BlockedSlotRepository(db)
        self.settings = get_settings()

    def list_all(self) -> list[Facility]:
        return self.facilities.list_all()

    def availability(
        self,
        facility_id: int,
        date_from: dt.date | None = None,
        date_to: dt.date | None = None,
    ) -> list[AvailabilitySlot]:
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

        slots: list[AvailabilitySlot] = []
        day = date_from
        while day <= date_to:
            for start in self._slot_starts(day):
                end = start + dt.timedelta(minutes=self.settings.slot_minutes)
                status, free = self._slot_state(
                    facility, bookings, blocked, start, end, now
                )
                slots.append(
                    AvailabilitySlot(
                        facility_id=facility.id,
                        date=day,
                        hour=start.hour,
                        status=status,
                        capacity=facility.capacity,
                        free_spots=free,
                    )
                )
            day += dt.timedelta(days=1)
        return slots

    def _slot_starts(self, day: dt.date) -> list[dt.datetime]:
        """Orele de început dintr-o zi, conform programului."""
        step = dt.timedelta(minutes=self.settings.slot_minutes)
        current = dt.datetime.combine(day, self.settings.opening_time)
        closing = dt.datetime.combine(day, self.settings.closing_time)
        starts = []
        while current + step <= closing:
            starts.append(current)
            current += step
        return starts

    @staticmethod
    def _slot_state(
        facility: Facility,
        bookings: list[Booking],
        blocked: list,
        start: dt.datetime,
        end: dt.datetime,
        now: dt.datetime,
    ) -> tuple[SlotStatus, int]:
        if start < now:
            return SlotStatus.PAST, 0
        if not facility.is_active:
            return SlotStatus.MAINTENANCE, 0
        for block in blocked:
            if block.start_time < end and block.end_time > start:
                if block.reason in _MAINTENANCE_REASONS:
                    return SlotStatus.MAINTENANCE, 0
                return SlotStatus.CLASS, 0
        taken = sum(1 for b in bookings if b.start_time < end and b.end_time > start)
        free = max(facility.capacity - taken, 0)
        return (SlotStatus.FREE if free > 0 else SlotStatus.BOOKED), free
