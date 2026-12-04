"""KAN-79: orarul universitar al zilei (`GET /admin/schedule`).

Pagina „Orar” a administratorului arată, pentru o zi:
- tabelul blocărilor: aparițiile activităților USV (cursuri, evenimente) și
  închiderile de mentenanță, în programul fiecărei facilități, în ordinea orei;
- câte un card de stare pentru fiecare facilitate;
- închiderea de mentenanță care trebuie urmărită (cea în desfășurare, altfel prima).

Totul vine din `blocked_slots`: o activitate are câte un rând pe apariție
(`activity_id`), o închidere are un rând (`incident_id`), scurtat la deblocare.
Doar citește; nu modifică nimic.
"""

from datetime import date, datetime

from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.core.time import now_local
from app.models import (
    ActivityType,
    BlockedSlot,
    BlockReason,
    Facility,
    Incident,
    IncidentStatus,
    IncidentType,
    UniversityActivity,
)
from app.repositories.blocked_slot_repository import BlockedSlotRepository
from app.repositories.facility_repository import FacilityRepository
from app.repositories.incident_repository import IncidentFilters, IncidentRepository
from app.schemas.facility import FacilityStatus
from app.schemas.incident import IncidentOut
from app.schemas.schedule import AdminScheduleOut, ScheduleEntry, ScheduleFacility
from app.services.incident_service import INCIDENT_TITLE, IncidentService

# Lunile, prescurtate ca în interfață („8 ian.”).
_MONTHS = (
    "ian.", "feb.", "mar.", "apr.", "mai", "iun.",
    "iul.", "aug.", "sept.", "oct.", "nov.", "dec.",
)  # fmt: skip

# Reparațiile și defecțiunile sunt „repair”; curățenia și mentenanța, „maintenance”.
_REPAIR_TYPES = {IncidentType.REPAIR, IncidentType.EQUIPMENT_FAILURE}

# Blocările vechi (fără activitate sau incident): felul vine din motiv.
_LEGACY_BLOCK = {
    BlockReason.UNIVERSITY_COURSE: ("course", "Curs universitar"),
    BlockReason.UNIVERSITY_EVENT: ("event", "Eveniment USV"),
    BlockReason.REPAIR: ("repair", "Reparație"),
    BlockReason.MAINTENANCE: ("maintenance", "Mentenanță"),
    BlockReason.CLEANING: ("maintenance", "Igienizare"),
    BlockReason.OTHER: ("maintenance", "Interval blocat"),
}

# Câte închideri active dintr-o zi se iau în calcul pentru `activeIncident`.
_INCIDENTS_PER_DAY = 100


def _clock(start: datetime, end: datetime) -> str:
    """„14:00–16:00”."""
    return f"{start:%H:%M}–{end:%H:%M}"


class ScheduleService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.facilities = FacilityRepository(db)
        self.blocked_slots = BlockedSlotRepository(db)

    def day(self, day: date, facility_id: int | None = None) -> AdminScheduleOut:
        """Orarul zilei. `facility_id` restrânge doar tabelul; cardurile rămân toate."""
        facilities = self.facilities.list_all()
        if facility_id is not None and all(f.id != facility_id for f in facilities):
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        by_id = {f.id: f for f in facilities}

        # Fiecare facilitate are programul ei (KAN-82): se citesc blocările din
        # toată fereastra zilei, apoi fiecare rând se taie la programul facilității.
        entries: list[ScheduleEntry] = []
        if facilities:
            opening = datetime.combine(day, min(f.opening_time for f in facilities))
            closing = datetime.combine(day, max(f.closing_time for f in facilities))
            for slot in self.blocked_slots.list_between(opening, closing):
                entry = self._entry(slot, by_id.get(slot.facility_id), day)
                if entry is not None:
                    entries.append(entry)

        return AdminScheduleOut(
            date=day,
            facilities=[self._card(f, day, entries) for f in facilities],
            entries=[
                e
                for e in entries
                if facility_id is None or e.facility_id == facility_id
            ],
            active_incident=self._active_incident(day),
        )

    # ---------- rândurile tabelului ----------
    def _entry(
        self, slot: BlockedSlot, facility: Facility | None, day: date
    ) -> ScheduleEntry | None:
        """Rândul unui interval blocat, tăiat la programul facilității în ziua
        aleasă (o închidere de mai multe zile apare în fiecare zi, de la deschidere
        la închidere). `None` dacă blocarea nu atinge programul facilității."""
        if facility is None:
            return None
        opening = datetime.combine(day, facility.opening_time)
        closing = datetime.combine(day, facility.closing_time)
        if slot.start_time >= closing or slot.end_time <= opening:
            return None
        if slot.activity_id is not None:
            activity = self.db.get(UniversityActivity, slot.activity_id)
            course = activity.type == ActivityType.COURSE
            kind = "Curs universitar" if course else "Eveniment USV"
            title = activity.name
            source = f"{kind} · {activity.organizer}"
            block_type = activity.type.value
        elif slot.incident_id is not None:
            incident = self.db.get(Incident, slot.incident_id)
            title = INCIDENT_TITLE[incident.type]
            source = f"Incident {incident.code}"
            block_type = "repair" if incident.type in _REPAIR_TYPES else "maintenance"
        else:
            block_type, label = _LEGACY_BLOCK[slot.reason]
            title = slot.description or label
            source = "Blocare manuală"
        return ScheduleEntry(
            start_time=max(slot.start_time, opening),
            end_time=min(slot.end_time, closing),
            title=title,
            facility_id=slot.facility_id,
            facility_name=facility.name,
            source=source,
            block_type=block_type,
            activity_id=slot.activity_id,
            incident_id=slot.incident_id,
        )

    # ---------- cardurile de stare ----------
    def _card(
        self, facility: Facility, day: date, entries: list[ScheduleEntry]
    ) -> ScheduleFacility:
        """Starea facilității în ziua aleasă (mentenanța are prioritate)."""

        def card(status: FacilityStatus, label: str, note: str) -> ScheduleFacility:
            return ScheduleFacility(
                facility_id=facility.id,
                name=facility.name,
                status=status,
                status_label=label,
                note=note,
            )

        if not facility.is_active:
            return card(FacilityStatus.CLOSED, "Închisă", "Indisponibilă momentan")
        own = [e for e in entries if e.facility_id == facility.id]
        closure = next(
            (e for e in own if e.block_type in ("repair", "maintenance")), None
        )
        if closure is not None:
            label = (
                "Reparație activă"
                if closure.block_type == "repair"
                else "Mentenanță programată"
            )
            hours = _clock(closure.start_time, closure.end_time)
            note = f"{self._day_label(day)} · {hours}"
            return card(FacilityStatus.UNDER_MAINTENANCE, label, note)
        activities = [e for e in own if e.block_type in ("course", "event")]
        if activities:
            first = activities[0]
            kind = "Curs" if first.block_type == "course" else "Eveniment"
            note = f"{kind} · {_clock(first.start_time, first.end_time)}"
            if len(activities) > 1:
                note += f" (+{len(activities) - 1})"
            return card(FacilityStatus.UNIVERSITY_ACTIVITY, "Activități USV", note)
        note = (
            f"{facility.capacity} rezervări simultane"
            if facility.capacity > 1
            else "Fără blocări"
        )
        return card(FacilityStatus.OPERATIONAL, "În funcțiune", note)

    @staticmethod
    def _day_label(day: date) -> str:
        """„Astăzi” sau „8 ian.”."""
        if day == now_local().date():
            return "Astăzi"
        return f"{day.day} {_MONTHS[day.month - 1]}"

    # ---------- închiderea urmărită ----------
    def _active_incident(self, day: date) -> IncidentOut | None:
        """Închiderea activă din zi: întâi cea în desfășurare, apoi cea mai devreme."""
        now = now_local()
        incidents, _ = IncidentRepository(self.db).list_page(
            IncidentFilters(
                date_from=day, date_to=day, now=now, status=IncidentStatus.ACTIVE
            ),
            1,
            _INCIDENTS_PER_DAY,
        )
        if not incidents:
            return None
        chosen = min(incidents, key=lambda i: (i.start_time > now, i.start_time, i.id))
        return IncidentService(self.db).present(chosen)
