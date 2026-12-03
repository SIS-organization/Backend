"""KAN-56: închiderile de mentenanță – previzualizarea impactului.

Pasul „Impact înainte de confirmare” din fluxul **Închidere de Mentenanță**:
administratorul vede ce ar face blocarea, fără ca nimic să fie modificat
(„Ciornă – nicio acțiune aplicată”). Blocarea efectivă vine în KAN-57.

Reguli (aceleași ca în frontend):
- facilitatea există (altfel 404);
- începutul și sfârșitul sunt la ore fixe, sfârșitul este după început și în
  viitor, începutul cel mult în ora curentă (o urgență poate începe „acum”),
  iar blocarea durează cel mult 7 zile (422 INVALID_TIME_RANGE);
- facilitatea nu este deja închisă pentru mentenanță în acel interval
  (409 INCIDENT_OVERLAP); activitățile USV nu opresc blocarea;
- rezervările afectate sunt cele active, suprapuse, care nu s-au terminat;
  studenților li se restituie cota lunară;
- persoanele de pe lista de așteptare pentru interval primesc doar o informare.

`impactToken` este amprenta impactului (HMAC peste facilitate, interval și
rezervările afectate). Trimisă înapoi la blocare, arată dacă între timp s-a
schimbat ceva (o rezervare nouă sau anulată) și cere o nouă revizuire.
"""

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.security import derive_key
from app.core.time import now_local, to_local_naive
from app.models import Booking, Facility, Incident, UserRole
from app.repositories.blocked_slot_repository import BlockedSlotRepository
from app.repositories.booking_repository import BookingRepository
from app.repositories.facility_repository import FacilityRepository
from app.repositories.waitlist_repository import WaitlistRepository
from app.schemas.incident import (
    AffectedBookingImpact,
    IncidentCreate,
    IncidentPreviewOut,
)
from app.services.booking_service import BookingService

# O blocare durează cel mult o săptămână; pentru mai mult se face alta, ulterior.
MAX_BLOCK = timedelta(days=7)

# Scopul cheii pentru amprenta impactului (cheie separată de cele ale JWT).
IMPACT_TOKEN_PURPOSE = "incident_impact"


@dataclass(frozen=True)
class Impact:
    """Ce ar face blocarea: intervalul local și rezervările care s-ar anula."""

    facility: Facility
    start: datetime
    end: datetime
    bookings: list[Booking]
    waitlist_informed: int


def refunds_quota(booking: Booking) -> bool:
    """Doar studenții au cotă lunară inclusă, deci doar lor li se restituie."""
    return booking.user.role == UserRole.STUDENT


def impact_token(
    facility_id: int, start: datetime, end: datetime, ids: list[int]
) -> str:
    """Amprenta impactului: aceeași doar dacă facilitatea, intervalul și
    rezervările afectate sunt aceleași. Semnată, ca să nu poată fi fabricată."""
    message = "|".join(
        [
            str(facility_id),
            start.isoformat(),
            end.isoformat(),
            ",".join(str(i) for i in sorted(ids)),
        ]
    )
    digest = hmac.new(
        derive_key(IMPACT_TOKEN_PURPOSE), message.encode(), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class IncidentService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.facilities = FacilityRepository(db)
        self.bookings = BookingRepository(db)
        self.blocked_slots = BlockedSlotRepository(db)
        self.waitlist = WaitlistRepository(db)

    # ---------- previzualizare (KAN-56) ----------
    def preview(self, body: IncidentCreate) -> IncidentPreviewOut:
        """Impactul blocării. Doar citește: nu scrie nimic și nu notifică pe nimeni."""
        impact = self._impact(body, lock=False)
        affected = [
            AffectedBookingImpact(
                booking_id=b.id,
                code=BookingService.code(b),
                user_name=f"{b.user.first_name} {b.user.last_name}",
                user_role=b.user.role,
                start_time=b.start_time,
                end_time=b.end_time,
                quota_will_be_refunded=refunds_quota(b),
            )
            for b in impact.bookings
        ]
        return IncidentPreviewOut(
            facility_id=impact.facility.id,
            start_time=impact.start,
            end_time=impact.end,
            duration_hours=(impact.end - impact.start) / timedelta(hours=1),
            affected_bookings=affected,
            affected_count=len(affected),
            quota_refunds=sum(1 for a in affected if a.quota_will_be_refunded),
            waitlist_informed=impact.waitlist_informed,
            channels=list(dict.fromkeys(body.notify_channels)),
            impact_token=impact_token(
                impact.facility.id,
                impact.start,
                impact.end,
                [b.id for b in impact.bookings],
            ),
        )

    # ---------- reguli comune (folosite și la blocare, KAN-57) ----------
    def _impact(self, body: IncidentCreate, *, lock: bool) -> Impact:
        """Validează cererea și calculează impactul.

        Cu `lock=True` (la blocare) facilitatea rămâne blocată până la commit, ca
        o rezervare simultană să nu se strecoare între verificare și salvare.
        """
        facility = (
            self.facilities.get_for_update(body.facility_id)
            if lock
            else self.facilities.get(body.facility_id)
        )
        if facility is None:
            raise NotFoundError("Facilitatea nu există.")
        start, end = self._interval(body)

        closure = self.blocked_slots.find_closure_overlapping(facility.id, start, end)
        if closure is not None:
            where = (
                f" ({Incident.code_for(closure.incident_id)})"
                if closure.incident_id is not None
                else ""
            )
            raise ConflictError(
                f"Facilitatea este deja blocată în acest interval{where}. "
                "Modifică intervalul.",
                code="INCIDENT_OVERLAP",
            )

        # Rezervările deja terminate nu se mai anulează.
        now = now_local()
        bookings = self.bookings.list_active_overlapping(
            facility.id, max(start, now), end
        )
        bookings.sort(key=lambda b: (b.start_time, b.id))
        waiting = self.waitlist.count_waiting_users(facility.id, max(start, now), end)
        return Impact(
            facility=facility,
            start=start,
            end=end,
            bookings=bookings,
            waitlist_informed=waiting,
        )

    @staticmethod
    def _interval(body: IncidentCreate) -> tuple[datetime, datetime]:
        """Intervalul în ora locală, verificat (422 INVALID_TIME_RANGE)."""
        start, end = to_local_naive(body.start_time), to_local_naive(body.end_time)
        now = now_local()

        def invalid(message: str) -> UnprocessableError:
            return UnprocessableError(message, code="INVALID_TIME_RANGE")

        if any((t.minute, t.second, t.microsecond) != (0, 0, 0) for t in (start, end)):
            raise invalid("Începutul și sfârșitul trebuie să fie la ore fixe.")
        if end <= start:
            raise invalid("Sfârșitul trebuie să fie după început.")
        if end <= now:
            raise invalid("Intervalul s-a încheiat deja.")
        if start < now.replace(minute=0, second=0, microsecond=0):
            raise invalid("Începutul nu poate fi în trecut.")
        if end - start > MAX_BLOCK:
            raise invalid("O blocare durează cel mult 7 zile.")
        return start, end
