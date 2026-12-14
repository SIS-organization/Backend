"""KAN-112: gradul de ocupare al facilităților, pe zile și pe ore.

Pentru fiecare facilitate și fiecare oră din programul ei, în perioada aleasă:
  * locurile = capacitatea (1 la teren, 4 la bazin...);
  * o oră blocată (activitate USV, mentenanță) nu are locuri disponibile;
  * rezervate = rezervările neanulate (active sau încheiate) care acoperă ora,
    cel mult cât capacitatea; o rezervare care ar cădea pe o oră blocată nu se
    numără (ora nu era disponibilă).
Rezultatul este agregat pe zile, pe zile ale săptămânii, pe ore și într-o hartă
„zi a săptămânii × oră”, cu cele mai aglomerate și cele mai goale intervale.
Doar date agregate, fără informații despre utilizatori.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, NotFoundError
from app.models import BlockedSlot, Booking, BookingStatus, Facility
from app.repositories.facility_repository import FacilityRepository
from app.schemas.occupancy import (
    DayOccupancy,
    FacilityOccupancy,
    HeatmapCell,
    HourOccupancy,
    OccupancyReport,
    OccupancyTotals,
    WeekdayOccupancy,
)

# O perioadă de cel mult un trimestru (răspunsul are câte un rând pe zi).
MAX_PERIOD_DAYS = 92
RANKED_CELLS = 3
WEEKDAYS = ["Luni", "Marți", "Miercuri", "Joi", "Vineri", "Sâmbătă", "Duminică"]
_COUNTED = (BookingStatus.CONFIRMED, BookingStatus.COMPLETED)


@dataclass
class Counter:
    """Ore-loc din program, blocate și rezervate."""

    places: int = 0
    blocked: int = 0
    booked: int = 0

    def add(self, places: int, blocked: int, booked: int) -> None:
        self.places += places
        self.blocked += blocked
        self.booked += booked

    def merge(self, other: "Counter") -> None:
        self.add(other.places, other.blocked, other.booked)

    def totals(self) -> dict:
        available = self.places - self.blocked
        return {
            "places": self.places,
            "blocked": self.blocked,
            "available": available,
            "booked": self.booked,
            "free": available - self.booked,
            "rate": round(self.booked * 100 / available, 1) if available else None,
        }


def _hours(facility: Facility) -> list[time]:
    """Orele de început din programul facilității (intervale de 60 de minute)."""
    first = facility.opening_time.hour + (1 if facility.opening_time.minute else 0)
    last = facility.closing_time.hour  # ultima oră începe cu o oră înainte
    return [time(hour) for hour in range(first, last)]


def _cells(start: datetime, end: datetime) -> list[datetime]:
    """Începutul fiecărei ore (din oră fixă) atinse de intervalul [start, end)."""
    cell = start.replace(minute=0, second=0, microsecond=0)
    cells = []
    while cell < end:
        cells.append(cell)
        cell += timedelta(hours=1)
    return cells


class OccupancyService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.facilities = FacilityRepository(db)

    def report(
        self, date_from: date, date_to: date, facility_id: int | None = None
    ) -> OccupancyReport:
        """Ocuparea în perioada [date_from, date_to] (zile întregi, ora locală)."""
        if date_to < date_from:
            raise AppError(
                "Data `to` nu poate fi înaintea datei `from`.", code="VALIDATION_ERROR"
            )
        if (date_to - date_from).days + 1 > MAX_PERIOD_DAYS:
            raise AppError(
                f"Perioada poate avea cel mult {MAX_PERIOD_DAYS} de zile.",
                code="VALIDATION_ERROR",
            )
        if facility_id is None:
            facilities = self.facilities.list_all()
        else:
            facility = self.facilities.get(facility_id)
            if facility is None:
                raise NotFoundError(f"Facilitatea {facility_id} nu există.")
            facilities = [facility]

        start = datetime.combine(date_from, time())
        end = datetime.combine(date_to + timedelta(days=1), time())
        overall = Counter()
        results = []
        for facility in facilities:
            result, counter = self._facility(facility, date_from, date_to, start, end)
            overall.merge(counter)
            results.append(result)
        return OccupancyReport(
            date_from=date_from,
            date_to=date_to,
            overall=OccupancyTotals(**overall.totals()),
            facilities=results,
        )

    # ---------- o facilitate ----------
    def _facility(
        self,
        facility: Facility,
        date_from: date,
        date_to: date,
        start: datetime,
        end: datetime,
    ) -> tuple[FacilityOccupancy, Counter]:
        booked = self._booked_cells(facility.id, start, end)
        blocked = self._blocked_cells(facility.id, start, end)
        hours = _hours(facility)
        capacity = facility.capacity

        total = Counter()
        by_day: dict[date, Counter] = {}
        by_weekday: dict[int, Counter] = defaultdict(Counter)
        by_hour: dict[time, Counter] = defaultdict(Counter)
        heatmap: dict[tuple[int, time], Counter] = defaultdict(Counter)

        day = date_from
        while day <= date_to:
            day_counter = by_day.setdefault(day, Counter())
            for hour in hours:
                cell = datetime.combine(day, hour)
                if cell in blocked:
                    values = (capacity, capacity, 0)
                else:
                    values = (capacity, 0, min(capacity, booked.get(cell, 0)))
                weekday = day.isoweekday()
                for counter in (
                    total,
                    day_counter,
                    by_weekday[weekday],
                    by_hour[hour],
                    heatmap[(weekday, hour)],
                ):
                    counter.add(*values)
            day += timedelta(days=1)

        cells = [
            HeatmapCell(
                weekday=weekday,
                label=WEEKDAYS[weekday - 1],
                hour=f"{hour:%H:%M}",
                **counter.totals(),
            )
            for (weekday, hour), counter in sorted(heatmap.items())
        ]
        ranked = [c for c in cells if c.available > 0]
        # La egalitate: întâi zilele și orele mai devreme (ordinea din hartă).
        busiest = sorted(ranked, key=lambda c: -c.rate)[:RANKED_CELLS]
        quietest = sorted(ranked, key=lambda c: c.rate)[:RANKED_CELLS]
        result = FacilityOccupancy(
            facility_id=facility.id,
            name=facility.name,
            capacity=capacity,
            opening_time=f"{facility.opening_time:%H:%M}",
            closing_time=f"{facility.closing_time:%H:%M}",
            totals=OccupancyTotals(**total.totals()),
            days=[
                DayOccupancy(date=d, weekday=d.isoweekday(), **c.totals())
                for d, c in by_day.items()
            ],
            by_weekday=[
                WeekdayOccupancy(weekday=w, label=WEEKDAYS[w - 1], **c.totals())
                for w, c in sorted(by_weekday.items())
            ],
            by_hour=[
                HourOccupancy(hour=f"{h:%H:%M}", **c.totals())
                for h, c in sorted(by_hour.items())
            ],
            heatmap=cells,
            busiest=busiest,
            quietest=quietest,
        )
        return result, total

    def _booked_cells(
        self, facility_id: int, start: datetime, end: datetime
    ) -> dict[datetime, int]:
        """Câte rezervări neanulate acoperă fiecare oră a perioadei."""
        rows = self.db.execute(
            select(Booking.start_time, Booking.end_time).where(
                Booking.facility_id == facility_id,
                Booking.status.in_(_COUNTED),
                Booking.start_time < end,
                Booking.end_time > start,
            )
        )
        counts: dict[datetime, int] = defaultdict(int)
        for booking_start, booking_end in rows:
            for cell in _cells(max(booking_start, start), min(booking_end, end)):
                counts[cell] += 1
        return counts

    def _blocked_cells(
        self, facility_id: int, start: datetime, end: datetime
    ) -> set[datetime]:
        """Orele perioadei atinse de o blocare (activitate USV, mentenanță)."""
        rows = self.db.execute(
            select(BlockedSlot.start_time, BlockedSlot.end_time).where(
                BlockedSlot.facility_id == facility_id,
                BlockedSlot.start_time < end,
                BlockedSlot.end_time > start,
            )
        )
        blocked: set[datetime] = set()
        for block_start, block_end in rows:
            blocked.update(_cells(max(block_start, start), min(block_end, end)))
        return blocked
