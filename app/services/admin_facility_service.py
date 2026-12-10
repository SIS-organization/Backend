"""KAN-82: administrarea facilităților, fără SQL.

- `POST /admin/facilities`: adaugă o facilitate (nume unic, sporturi, dotări,
  program, capacitate);
- `PUT /admin/facilities/{id}`: o actualizează;
- `DELETE /admin/facilities/{id}`: o dezactivează („soft delete”).

Ce înseamnă dezactivarea: rândul rămâne (`is_active = false`), deci rezervările,
activitățile, închiderile și jurnalul care o folosesc rămân în istoric; facilitatea
apare `closed` în catalog și nu mai poate fi rezervată (409 la `POST /bookings` și
la lista de așteptare). Se poate dezactiva doar o facilitate fără rezervări active
neîncheiate: acelea se anulează întâi (anulare administrativă sau închidere de
mentenanță), ca utilizatorii să fie anunțați și cotele restituite.

Reguli de siguranță:
- numele este unic, fără să țină cont de litere mari, diacritice sau spații în plus
  („sala de sport” = „Sală de sport”); verificarea și salvarea rulează sub o
  blocare PostgreSQL, ca două cereri simultane să nu creeze același nume;
- facilitatea este blocată (`SELECT … FOR UPDATE`) cât timp se verifică și se
  modifică: o rezervare simultană așteaptă și vede noua stare (aceeași blocare o
  folosește `POST /bookings`);
- programul nu poate fi micșorat peste rezervări sau activități USV viitoare, iar
  capacitatea nu poate scădea sub rezervările deja făcute într-un interval (409);
- fiecare modificare se scrie în jurnal, în aceeași tranzacție.
"""

from dataclasses import asdict, dataclass
from datetime import time
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.search import normalize
from app.core.time import now_local
from app.models import AuditEventType, Facility, User, WaitlistStatus
from app.repositories.blocked_slot_repository import BlockedSlotRepository
from app.repositories.booking_repository import BookingRepository
from app.repositories.facility_repository import FacilityRepository
from app.repositories.waitlist_repository import WaitlistRepository
from app.schemas.admin_facility import DEFAULT_CAMPUS, FacilityWrite
from app.services.audit_service import AuditService
from app.services.facility_catalog import (
    AMENITY_LABELS,
    SPORT_LABELS,
    known_amenities,
    known_sports,
    type_for_sports,
)
from app.services.waitlist_offers import WaitlistOffers


def facility_reference(facility: Facility) -> str:
    """Referința din jurnal (ex. „FAC-5”)."""
    return f"FAC-{facility.id}"


def _name_key(name: str) -> str:
    """Numele comparat la verificarea unicității: litere mici, fără diacritice și
    cu spațiile strânse („  Sala  de SPORT ” → „sala de sport”)."""
    return " ".join(normalize(name).split())


def _hours(opening: time, closing: time) -> str:
    """„08:00–21:00”."""
    return f"{opening:%H:%M}–{closing:%H:%M}"


def _price(value: Decimal) -> str:
    """„15,00 lei”."""
    return f"{value:.2f}".replace(".", ",") + " lei"


def _ensure_valid_prices(body: FacilityWrite) -> None:
    """Prețul redus nu poate depăși prețul întreg (400 `INVALID_PRICING`)."""
    if body.reduced_price > body.full_price:
        raise AppError(
            "Prețul redus nu poate fi mai mare decât prețul întreg.",
            code="INVALID_PRICING",
        )


def _labels(codes: list[str], kind: str) -> str:
    """Etichetele afișate pentru o listă de coduri („Baschet, Volei”)."""
    if kind == "sports":
        names = [SPORT_LABELS[c] for c in known_sports(codes)]
    else:
        names = [AMENITY_LABELS[c] for c in known_amenities(codes)]
    return ", ".join(names) or "—"


@dataclass(frozen=True)
class _Values:
    """Valorile cerute pentru o facilitate, gata de salvat."""

    name: str
    location: str
    description: str | None
    image_url: str | None
    sports: list[str]
    amenities: list[str]
    opening_time: time
    closing_time: time
    capacity: int
    full_price: Decimal
    reduced_price: Decimal

    @classmethod
    def from_body(cls, body: FacilityWrite, capacity: int) -> "_Values":
        """Corpul cererii transformat în valorile coloanelor."""
        return cls(
            name=body.name,
            location=body.campus or DEFAULT_CAMPUS,
            description=body.description or None,
            image_url=body.image,
            sports=[s.value for s in body.sports],
            amenities=[a.value for a in body.amenities],
            opening_time=body.opening,
            closing_time=body.closing,
            capacity=capacity,
            full_price=body.full_price,
            reduced_price=body.reduced_price,
        )


class AdminFacilityService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.facilities = FacilityRepository(db)
        self.bookings = BookingRepository(db)
        self.blocked_slots = BlockedSlotRepository(db)
        self.waitlist = WaitlistRepository(db)
        self.audit = AuditService(db)

    # ---------- creare ----------
    def create(self, admin: User, body: FacilityWrite) -> Facility:
        """Adaugă o facilitate activă; totul (cu jurnalul) într-o tranzacție."""
        _ensure_valid_prices(body)
        self.facilities.lock_catalog()
        self._ensure_unique_name(body.name)
        values = _Values.from_body(body, capacity=body.capacity or 1)
        facility = self.facilities.add(
            Facility(type=type_for_sports(body.sports), **asdict(values))
        )
        self.audit.record(
            AuditEventType.FACILITY_CREATED,
            "Facilitate adăugată",
            actor_id=admin.id,
            description=(
                f"{facility.name} · {_labels(facility.sports, 'sports')} · "
                f"Program {_hours(facility.opening_time, facility.closing_time)} · "
                f"Capacitate {facility.capacity} · Preț "
                f"{_price(facility.full_price)}, redus "
                f"{_price(facility.reduced_price)}"
            ),
            result="Adăugată",
            reference=facility_reference(facility),
            facility_id=facility.id,
        )
        self.db.commit()
        self.db.refresh(facility)
        return facility

    # ---------- actualizare ----------
    def update(self, admin: User, facility_id: int, body: FacilityWrite) -> Facility:
        """Înlocuiește datele facilității (vezi `FacilityWrite`). Fără nicio
        schimbare nu se scrie nimic (nici în jurnal). Prețurile noi se aplică doar
        rezervărilor create după salvare (cele existente își păstrează prețul)."""
        _ensure_valid_prices(body)
        self.facilities.lock_catalog()
        facility = self.facilities.get_for_update(facility_id)
        if facility is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        self._ensure_unique_name(body.name, exclude_id=facility.id)
        capacity = body.capacity if body.capacity is not None else facility.capacity
        values = _Values.from_body(body, capacity=capacity)

        changes = self._changes(facility, values)
        if not changes:
            self.db.rollback()  # eliberează blocările; nu s-a modificat nimic
            return facility
        self._ensure_hours_fit(facility, values)
        self._ensure_capacity_fits(facility, values)

        old_capacity = facility.capacity
        for column, value in asdict(values).items():
            setattr(facility, column, value)
        facility.type = type_for_sports(body.sports)
        self.db.flush()

        description = f"{facility.name} · " + "; ".join(changes)
        offers = self._offer_new_spots(facility, old_capacity)
        if offers:
            description += f" · {offers} oferte din lista de așteptare"
        self.audit.record(
            AuditEventType.FACILITY_UPDATED,
            "Facilitate actualizată",
            actor_id=admin.id,
            description=description,
            result="Actualizată",
            reference=facility_reference(facility),
            facility_id=facility.id,
        )
        self.db.commit()
        self.db.refresh(facility)
        return facility

    @staticmethod
    def _changes(facility: Facility, new: _Values) -> list[str]:
        """Ce se schimbă, în cuvinte, pentru jurnal (listă goală = nimic)."""
        changes: list[str] = []
        if facility.name != new.name:
            changes.append(f"Nume: {facility.name} → {new.name}")
        if facility.location != new.location:
            changes.append(f"Campus: {facility.location} → {new.location}")
        if facility.description != new.description:
            changes.append("Descriere modificată")
        if facility.image_url != new.image_url:
            changes.append("Imagine modificată")
        if list(facility.sports) != new.sports:
            changes.append(
                f"Sporturi: {_labels(facility.sports, 'sports')} → "
                f"{_labels(new.sports, 'sports')}"
            )
        if list(facility.amenities) != new.amenities:
            changes.append(
                f"Dotări: {_labels(facility.amenities, 'amenities')} → "
                f"{_labels(new.amenities, 'amenities')}"
            )
        old_hours = _hours(facility.opening_time, facility.closing_time)
        new_hours = _hours(new.opening_time, new.closing_time)
        if old_hours != new_hours:
            changes.append(f"Program: {old_hours} → {new_hours}")
        if facility.capacity != new.capacity:
            changes.append(f"Capacitate: {facility.capacity} → {new.capacity}")
        if facility.full_price != new.full_price:
            changes.append(
                f"Preț întreg: {_price(facility.full_price)} → {_price(new.full_price)}"
            )
        if facility.reduced_price != new.reduced_price:
            changes.append(
                f"Preț redus: {_price(facility.reduced_price)} → "
                f"{_price(new.reduced_price)}"
            )
        return changes

    def _ensure_hours_fit(self, facility: Facility, new: _Values) -> None:
        """Programul nou trebuie să cuprindă rezervările și activitățile USV care
        nu s-au încheiat (altfel ar rămâne în afara programului)."""
        if (new.opening_time, new.closing_time) == (
            facility.opening_time,
            facility.closing_time,
        ):
            return
        now = now_local()
        bookings = self.bookings.count_active_outside_hours(
            facility.id, now, new.opening_time, new.closing_time
        )
        activities = self.blocked_slots.count_activities_outside_hours(
            facility.id, now, new.opening_time, new.closing_time
        )
        if bookings or activities:
            raise ConflictError(
                "Programul nou lasă în afară rezervări sau activități USV care nu "
                "s-au încheiat. Anulează-le sau mută-le întâi.",
                code="FACILITY_HOURS_CONFLICT",
                extensions={
                    "affectedBookings": bookings,
                    "affectedActivities": activities,
                },
            )

    def _ensure_capacity_fits(self, facility: Facility, new: _Values) -> None:
        """Capacitatea nu poate scădea sub rezervările deja făcute într-un interval."""
        if new.capacity >= facility.capacity:
            return
        taken = self.bookings.max_concurrent_from(facility.id, now_local())
        if taken > new.capacity:
            raise ConflictError(
                f"Există un interval cu {taken} rezervări active; capacitatea nu "
                "poate fi mai mică.",
                code="FACILITY_CAPACITY_CONFLICT",
                extensions={"maxConcurrentBookings": taken},
            )

    def _offer_new_spots(self, facility: Facility, old_capacity: int) -> int:
        """Când crește capacitatea, locurile noi se oferă întâi celor din lista de
        așteptare (în ordinea înscrierii). Returnează câți au primit ofertă."""
        if facility.capacity <= old_capacity or not facility.is_active:
            return 0
        offers = WaitlistOffers(self.db)
        return sum(
            offers.offer_freed_slot(facility.id, start, end)
            for start, end in self.waitlist.open_slots_from(facility.id, now_local())
        )

    # ---------- dezactivare ----------
    def deactivate(self, admin: User, facility_id: int) -> None:
        """Dezactivează facilitatea („soft delete”); istoricul rămâne."""
        facility = self.facilities.get_for_update(facility_id)
        if facility is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        if not facility.is_active:
            raise ConflictError(
                "Facilitatea este deja dezactivată.", code="FACILITY_ALREADY_INACTIVE"
            )
        future = self.bookings.count_active_from(facility.id, now_local())
        if future:
            raise ConflictError(
                f"Facilitatea are {future} rezervări active care nu s-au încheiat. "
                "Anulează-le întâi (anulare administrativă sau închidere de "
                "mentenanță), ca utilizatorii să fie anunțați.",
                code="FACILITY_HAS_FUTURE_BOOKINGS",
                extensions={"futureBookings": future},
            )

        # Cine mai aștepta un loc aici nu îl mai poate primi.
        closed = self.waitlist.list_open_for_facility(facility.id)
        for entry in closed:
            entry.status = WaitlistStatus.EXPIRED
        facility.is_active = False

        description = facility.name
        if closed:
            description += f" · {len(closed)} intrări din lista de așteptare închise"
        self.audit.record(
            AuditEventType.FACILITY_DEACTIVATED,
            "Facilitate dezactivată",
            actor_id=admin.id,
            description=description,
            result="Dezactivată",
            reference=facility_reference(facility),
            facility_id=facility.id,
        )
        self.db.commit()

    # ---------- reguli ----------
    def _ensure_unique_name(self, name: str, exclude_id: int | None = None) -> None:
        """Numele nu poate repeta numele altei facilități (nici dezactivate), fără
        să conteze literele mari, diacriticele sau spațiile în plus."""
        wanted = _name_key(name)
        for other in self.facilities.list_all():
            if other.id != exclude_id and _name_key(other.name) == wanted:
                raise ConflictError(
                    f"Există deja o facilitate cu numele „{other.name}”.",
                    code="FACILITY_NAME_TAKEN",
                )
