"""Închiderile de mentenanță: previzualizarea (KAN-56), blocarea (KAN-57),
deblocarea anticipată (KAN-58), lista și istoricul fiecăreia (KAN-78).

Fluxul **Închidere de Mentenanță**: administratorul vede întâi impactul, fără ca
nimic să fie modificat („Ciornă – nicio acțiune aplicată”), apoi confirmă.
Blocarea este **atomică** (totul se aplică sau nimic, într-o singură tranzacție):
1. reverifică suprapunerile, cu facilitatea blocată (SELECT … FOR UPDATE);
2. marchează facilitatea indisponibilă pe perioadă (un `BlockedSlot` cu
   `incident_id`, deci rezervările și lista de așteptare o ocolesc automat);
3. anulează doar rezervările suprapuse care nu s-au terminat și restituie cotele
   studenților; locurile eliberate NU se oferă listei de așteptare;
4. creează notificările: titularilor rezervărilor anulate și celor care așteaptă
   un interval din perioadă (doar informare);
5. scrie totul în jurnal (KAN-59), cu administratorul ca autor.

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

Deblocarea anticipată (KAN-58), după confirmarea siguranței: intervalul blocat se
scurtează până la ora aleasă (sau dispare), deci orele rămase redevin libere.
Rezervările anulate NU se reactivează; titularii lor primesc o notificare că pot
rezerva din nou, iar locurile se oferă celor de pe lista de așteptare.

`impactToken` este amprenta impactului: „<nr. rezervări>.<HMAC>”, HMAC peste
facilitate, interval și rezervările afectate. Trimisă înapoi la blocare, arată
dacă între timp s-a schimbat ceva (409 IMPACT_CHANGED_REVIEW_REQUIRED).
"""

import base64
import hashlib
import hmac
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    AppError,
    ConflictError,
    NotFoundError,
    UnprocessableError,
)
from app.core.security import derive_key
from app.core.time import now_local, to_local_naive
from app.models import (
    AuditEventType,
    BlockedSlot,
    BlockReason,
    Booking,
    BookingStatus,
    Facility,
    Incident,
    IncidentStatus,
    IncidentType,
    Notification,
    NotificationCategory,
    User,
)
from app.models.enums import CancellationSource
from app.repositories.audit_log_repository import AuditLogRepository
from app.repositories.blocked_slot_repository import BlockedSlotRepository
from app.repositories.booking_repository import BookingRepository
from app.repositories.facility_repository import FacilityRepository
from app.repositories.incident_repository import IncidentFilters, IncidentRepository
from app.repositories.waitlist_repository import WaitlistRepository
from app.schemas.audit_log import AuditLogEntryOut
from app.schemas.incident import (
    AffectedBookingImpact,
    IncidentAuthor,
    IncidentCreate,
    IncidentFacility,
    IncidentOut,
    IncidentPreviewOut,
    IncidentReopen,
)
from app.schemas.payment import money
from app.services.audit_service import AuditService, describe_slot
from app.services.booking_service import BookingService
from app.services.notification_delivery_service import NotificationDeliveryService
from app.services.payment_service import PaymentService, lei
from app.services.quota_service import is_reduced
from app.services.waitlist_offers import WaitlistOffers

# O blocare durează cel mult o săptămână; pentru mai mult se face alta, ulterior.
MAX_BLOCK = timedelta(days=7)

# Scopul cheii pentru amprenta impactului (cheie separată de cele ale JWT).
IMPACT_TOKEN_PURPOSE = "incident_impact"

# Motivul intervalului blocat: toate sunt „mentenanță” pentru calendar și rezervări
# (409 FACILITY_UNDER_MAINTENANCE), dar păstrăm felul lucrării.
_BLOCK_REASON = {
    IncidentType.URGENT_CLEANING: BlockReason.CLEANING,
    IncidentType.SCHEDULED_CLEANING: BlockReason.CLEANING,
    IncidentType.REPAIR: BlockReason.REPAIR,
    IncidentType.EQUIPMENT_FAILURE: BlockReason.REPAIR,
    IncidentType.MAINTENANCE: BlockReason.MAINTENANCE,
}

# Problemele neprevăzute ajung la utilizatori ca alerte urgente.
_URGENT_TYPES = {IncidentType.URGENT_CLEANING, IncidentType.EQUIPMENT_FAILURE}

# Titlul închiderii, după tip (în jurnal și în notificări).
INCIDENT_TITLE = {
    IncidentType.URGENT_CLEANING: "Igienizare urgentă",
    IncidentType.SCHEDULED_CLEANING: "Igienizare programată",
    IncidentType.REPAIR: "Reparație",
    IncidentType.EQUIPMENT_FAILURE: "Defecțiune echipament",
    IncidentType.MAINTENANCE: "Mentenanță",
}


@dataclass(frozen=True)
class Impact:
    """Ce ar face blocarea: intervalul local și rezervările care s-ar anula."""

    facility: Facility
    start: datetime
    end: datetime
    bookings: list[Booking]
    waiting_user_ids: list[int]  # cei de pe lista de așteptare (doar informați)

    @property
    def token(self) -> str:
        return impact_token(
            self.facility.id, self.start, self.end, [b.id for b in self.bookings]
        )


def refunds_quota(booking: Booking) -> bool:
    """Doar o rezervare la preț redus își restituie locul din cele 4 ale lunii."""
    return is_reduced(booking)


def impact_token(
    facility_id: int, start: datetime, end: datetime, ids: list[int]
) -> str:
    """Amprenta impactului: aceeași doar dacă facilitatea, intervalul și
    rezervările afectate sunt aceleași. Semnată, ca să nu poată fi fabricată.

    Numărul de rezervări stă în clar în față (și este acoperit de semnătură), ca
    eroarea de la blocare să poată spune câte erau la previzualizare.
    """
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
    return f"{len(ids)}." + base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def affected_in_token(token: str) -> int | None:
    """Câte rezervări erau afectate la previzualizare (None dacă nu se poate citi)."""
    count, _, _ = token.partition(".")
    return int(count) if count.isdigit() and len(count) <= 6 else None


class IncidentService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.facilities = FacilityRepository(db)
        self.bookings = BookingRepository(db)
        self.blocked_slots = BlockedSlotRepository(db)
        self.waitlist = WaitlistRepository(db)
        self.incidents = IncidentRepository(db)
        self.audit = AuditService(db)
        # Alertele pe SMS / e-mail / push (KAN-84): puse în coadă în aceeași tranzacție.
        self.deliveries = NotificationDeliveryService(db)
        # Rambursarea integrală a plăților rezervărilor anulate.
        self.payments = PaymentService(db)

    # ---------- citire ----------
    def get(self, incident_id: int) -> Incident:
        incident = self.incidents.get(incident_id)
        if incident is None:
            raise NotFoundError(f"Incidentul {incident_id} nu există.")
        return incident

    def list_page(
        self,
        *,
        date_from: date | None,
        date_to: date | None,
        status: IncidentStatus | None,
        facility_id: int | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Incident], int]:
        """Blocările din zilele cerute (implicit azi; `to` implicit = `from`)."""
        now = now_local()
        first = date_from or now.date()
        last = date_to or first
        if last < first:
            raise AppError(
                "Data `to` nu poate fi înaintea datei `from`.", code="VALIDATION_ERROR"
            )
        return self.incidents.list_page(
            IncidentFilters(
                date_from=first,
                date_to=last,
                now=now,
                status=status,
                facility_id=facility_id,
            ),
            page,
            page_size,
        )

    def log(self, incident_id: int) -> list[AuditLogEntryOut]:
        """Istoricul intervenției: blocarea, anulările, notificările, redeschiderea."""
        self.get(incident_id)  # 404 dacă incidentul nu există
        return [
            AuditService.present(entry)
            for entry in AuditLogRepository(self.db).list_for_incident(incident_id)
        ]

    @staticmethod
    def status_of(incident: Incident) -> IncidentStatus:
        """Starea afișată: o blocare activă a cărei perioadă a trecut este „închisă”."""
        if (
            incident.status == IncidentStatus.ACTIVE
            and incident.end_time <= now_local()
        ):
            return IncidentStatus.CLOSED
        return incident.status

    def present(self, incident: Incident) -> IncidentOut:
        """Incidentul în forma din API (facilitatea și autorul cu nume)."""
        facility = self.db.get(Facility, incident.facility_id)
        author = self.db.get(User, incident.created_by_user_id)
        return IncidentOut(
            id=incident.id,
            code=incident.code,
            facility=IncidentFacility(id=facility.id, name=facility.name),
            type=incident.type,
            status=self.status_of(incident),
            public_reason=incident.public_reason,
            start_time=incident.start_time,
            end_time=incident.end_time,
            reopened_at=incident.reopened_from,
            affected_bookings=incident.affected_bookings,
            quotas_refunded=incident.quotas_refunded,
            notified_users=incident.notified_users,
            pending_notifications=0,
            created_by=IncidentAuthor(
                id=author.id, name=f"{author.first_name} {author.last_name}"
            ),
            created_at=incident.created_at,
        )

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
        to_refund, refund_total = self.payments.refundable(impact.bookings)
        return IncidentPreviewOut(
            facility_id=impact.facility.id,
            start_time=impact.start,
            end_time=impact.end,
            duration_hours=(impact.end - impact.start) / timedelta(hours=1),
            affected_bookings=affected,
            affected_count=len(affected),
            quota_refunds=sum(1 for a in affected if a.quota_will_be_refunded),
            waitlist_informed=len(impact.waiting_user_ids),
            payments_to_refund=to_refund,
            refund_total=money(refund_total),
            channels=list(dict.fromkeys(body.notify_channels)),
            impact_token=impact.token,
        )

    # ---------- blocare (KAN-57) ----------
    def create(self, admin: User, body: IncidentCreate) -> Incident:
        """Aplică blocarea: totul într-o tranzacție, cu un singur commit la final.

        Orice eroare (inclusiv la jurnal sau la notificări) anulează tot: nu rămâne
        o facilitate blocată fără rezervările anulate sau invers.
        """
        self._interval(body)  # întâi intervalul, apoi confirmarea (ca în frontend)
        if not body.confirmed:
            raise UnprocessableError(
                "Blocarea trebuie confirmată explicit (confirmed: true), după "
                "verificarea intervalului și a rezervărilor afectate.",
                code="CONFIRMATION_REQUIRED",
            )
        impact = self._impact(body, lock=True)
        self._ensure_same_impact(body.impact_token, impact)

        facility = impact.facility
        channels = list(dict.fromkeys(body.notify_channels))
        incident = self.incidents.add(
            Incident(
                facility_id=facility.id,
                type=body.type,
                status=IncidentStatus.ACTIVE,
                public_reason=body.public_reason,
                internal_note=body.internal_note or None,
                start_time=impact.start,
                end_time=impact.end,
                notify_channels=channels,
                created_by_user_id=admin.id,
            )
        )
        self.blocked_slots.add(
            BlockedSlot(
                facility_id=facility.id,
                created_by_user_id=admin.id,
                start_time=impact.start,
                end_time=impact.end,
                reason=_BLOCK_REASON[body.type],
                description=body.public_reason,
                incident_id=incident.id,
            )
        )
        refunds = self._cancel_bookings(impact.bookings, incident, facility, admin)
        notified = self._notify(impact, incident, facility)

        incident.affected_bookings = len(impact.bookings)
        incident.quotas_refunded = refunds
        incident.notified_users = len(notified)
        self.audit.record(
            AuditEventType.MAINTENANCE_CLOSURE,
            "Blocare aplicată",
            actor_id=admin.id,
            description=(
                f"{INCIDENT_TITLE[body.type]} · "
                f"{describe_slot(facility.name, impact.start, impact.end)} · "
                f"{body.public_reason}"
            ),
            result=self._summary(len(impact.bookings), refunds, len(notified)),
            reference=incident.code,
            facility_id=facility.id,
            incident_id=incident.id,
        )
        self.db.commit()
        return incident

    @staticmethod
    def _ensure_same_impact(token: str | None, impact: Impact) -> None:
        """Impactul retrimis (`impactToken`) trebuie să fie cel de acum.

        Fără token se aplică impactul curent (clientul a confirmat după o
        previzualizare proaspătă); comparația este în timp constant.
        """
        if token is None or hmac.compare_digest(token.encode(), impact.token.encode()):
            return
        current = len(impact.bookings)
        previous = affected_in_token(token)
        extensions = {"currentAffected": current}
        if previous is not None:
            extensions["previousAffected"] = previous
        raise ConflictError(
            "Impactul s-a modificat de la previzualizare (rezervări noi sau anulate). "
            "Revizuiește lista actualizată și confirmă din nou.",
            code="IMPACT_CHANGED_REVIEW_REQUIRED",
            extensions=extensions,
        )

    def _cancel_bookings(
        self,
        bookings: list[Booking],
        incident: Incident,
        facility: Facility,
        admin: User,
    ) -> int:
        """Anulează rezervările afectate; întoarce câte cote s-au restituit.

        Cota lunară se calculează din rezervările neanulate, deci anularea o
        restituie; o înregistrăm explicit în jurnal pentru fiecare student.
        Locul eliberat nu se oferă listei de așteptare: intervalul este blocat.
        """
        refunds = 0
        title = INCIDENT_TITLE[incident.type]
        category = (
            NotificationCategory.INCIDENT_URGENT
            if incident.type in _URGENT_TYPES
            else NotificationCategory.MAINTENANCE
        )
        reason = incident.public_reason.rstrip(".")
        for booking in bookings:
            code = BookingService.code(booking)
            refunded = refunds_quota(booking)
            booking.status = BookingStatus.CANCELLED
            booking.cancelled_by = CancellationSource.MAINTENANCE
            booking.cancel_reason = incident.public_reason
            refund = self.payments.refund_for_cancellation(
                booking,
                CancellationSource.MAINTENANCE,
                admin.id,
                f"{incident.code} · {incident.public_reason}",
            )
            quota_note = " Cota folosită ți-a fost restituită." if refunded else ""
            if refund is not None:
                quota_note += (
                    f" Plata de {lei(refund.amount)} a fost rambursată integral."
                )
            notification = Notification(
                user_id=booking.user_id,
                category=category,
                title=f"Rezervarea {code} a fost anulată",
                body=(
                    f"{facility.name}, {booking.start_time:%d.%m.%Y, %H:%M}–"
                    f"{booking.end_time:%H:%M}: {title.lower()}. Motiv: "
                    f"{reason}.{quota_note} Poți alege alt interval din calendar."
                ),
                booking_id=booking.id,
                incident_id=incident.id,
            )
            self.db.add(notification)
            # Pe canalele alese la blocare; referința este codul rezervării.
            self.deliveries.enqueue(notification, incident.notify_channels, code)
            self.audit.booking_cancelled(
                booking, code, actor=admin, incident_id=incident.id
            )
            if refunded:
                refunds += 1
                self.audit.record(
                    AuditEventType.QUOTA_REFUNDED,
                    "Cotă restituită",
                    actor_id=admin.id,
                    description=f"{code} · anulată din cauza mentenanței",
                    result="Restituită",
                    reference=code,
                    target_user_id=booking.user_id,
                    facility_id=facility.id,
                    incident_id=incident.id,
                )
        self.db.flush()
        return refunds

    def _notify(
        self, impact: Impact, incident: Incident, facility: Facility
    ) -> set[int]:
        """Notificarea în aplicație pentru cei de pe lista de așteptare, plus câte
        o intrare în jurnal pentru fiecare persoană notificată. Întoarce cine a
        fost notificat (titularii rezervărilor anulate și cei care așteaptă)."""
        period = describe_slot(facility.name, impact.start, impact.end)
        holders = {b.user_id for b in impact.bookings}
        for user_id in impact.waiting_user_ids:
            if user_id in holders:
                continue  # a primit deja notificarea despre rezervarea anulată
            notification = Notification(
                user_id=user_id,
                category=NotificationCategory.MAINTENANCE,
                title=f"{facility.name}: închidere temporară",
                body=(
                    f"{period}. Motiv: {incident.public_reason.rstrip('.')}. "
                    "Intervalele pe care le aștepți din această perioadă nu vor "
                    "fi disponibile."
                ),
                incident_id=incident.id,
            )
            self.db.add(notification)
            self.deliveries.enqueue(
                notification, incident.notify_channels, incident.code
            )
        notified = holders | set(impact.waiting_user_ids)
        channels = ", ".join(incident.notify_channels) or "doar în aplicație"
        for user_id in sorted(notified):
            self.audit.record(
                AuditEventType.NOTIFICATION_SENT,
                "Notificare despre închiderea de mentenanță",
                actor_id=None,
                description=f"{incident.code} · canale: {channels}",
                result="Trimisă în aplicație",
                reference=incident.code,
                target_user_id=user_id,
                facility_id=facility.id,
                incident_id=incident.id,
            )
        self.db.flush()
        return notified

    @staticmethod
    def _summary(cancelled: int, refunds: int, notified: int) -> str:
        """„Activă · 2 rezervări anulate · 1 cotă restituită · 3 notificați”."""
        parts = ["Activă"]
        if cancelled:
            parts.append(
                "1 rezervare anulată"
                if cancelled == 1
                else f"{cancelled} rezervări anulate"
            )
        if refunds:
            parts.append(
                "1 cotă restituită" if refunds == 1 else f"{refunds} cote restituite"
            )
        if notified:
            parts.append(
                "1 persoană notificată"
                if notified == 1
                else f"{notified} persoane notificate"
            )
        return " · ".join(parts)

    # ---------- deblocare anticipată (KAN-58) ----------
    def reopen(self, admin: User, incident_id: int, body: IncidentReopen) -> Incident:
        """Redeschide facilitatea de la `reopenFrom`; totul într-o tranzacție.

        Rezervările anulate de blocare rămân anulate (titularii au fost deja anunțați
        și poate și-au refăcut planurile); primesc doar vestea că pot rezerva din nou.
        """
        incident = self.incidents.get_for_update(incident_id)
        if incident is None:
            raise NotFoundError(f"Incidentul {incident_id} nu există.")
        if not body.safety_confirmed:
            raise UnprocessableError(
                "Deblocarea cere confirmarea siguranței de către echipa tehnică "
                "(safetyConfirmed: true).",
                code="SAFETY_CONFIRMATION_REQUIRED",
            )
        if self.status_of(incident) != IncidentStatus.ACTIVE:
            raise ConflictError(
                "Incidentul nu mai este activ (a fost deja redeschis sau perioada "
                "s-a încheiat).",
                code="INCIDENT_NOT_ACTIVE",
            )
        reopen_from = self._reopen_from(incident, body)
        facility = self.facilities.get_for_update(incident.facility_id)

        # 1. Orele rămase redevin libere: blocarea se scurtează sau dispare.
        slot = self.blocked_slots.get_for_incident(incident.id)
        if slot is not None:
            if reopen_from <= slot.start_time:
                self.blocked_slots.delete(slot)
            else:
                slot.end_time = min(slot.end_time, reopen_from)
        incident.status = IncidentStatus.REOPENED_EARLY
        incident.reopened_at = now_local()
        incident.reopened_from = reopen_from
        incident.reopened_by_user_id = admin.id
        self.db.flush()

        # 2. Cei ale căror rezervări au fost anulate pot rezerva din nou (doar anunț).
        announced = self._announce_reopening(incident, facility, reopen_from)
        # 3. Locurile libere se oferă listei de așteptare, ca la o anulare obișnuită.
        offers = self._offer_freed_places(facility, reopen_from, incident.end_time)

        self.audit.record(
            AuditEventType.FACILITY_REOPENED,
            "Deblocare anticipată",
            actor_id=admin.id,
            description=(
                f"{facility.name} redevine disponibilă de la "
                f"{reopen_from:%d.%m.%Y, %H:%M} "
                f"(blocarea era până la {incident.end_time:%d.%m.%Y, %H:%M}). "
                "Siguranța a fost confirmată de echipa tehnică."
            ),
            result=self._reopen_summary(announced, offers),
            reference=incident.code,
            facility_id=facility.id,
            incident_id=incident.id,
        )
        self.db.commit()
        return incident

    @staticmethod
    def _reopen_from(incident: Incident, body: IncidentReopen) -> datetime:
        """Ora de redeschidere: fixă, în perioada blocării, cel mult ora curentă."""
        value = to_local_naive(body.reopen_from)
        if (value.minute, value.second, value.microsecond) != (0, 0, 0):
            raise UnprocessableError(
                "Ora de redeschidere trebuie să fie o oră fixă.",
                code="INVALID_TIME_RANGE",
            )
        if not incident.start_time <= value < incident.end_time:
            raise UnprocessableError(
                "Ora de redeschidere trebuie să fie în intervalul blocării.",
                code="INVALID_TIME_RANGE",
            )
        if value < now_local().replace(minute=0, second=0, microsecond=0):
            raise UnprocessableError(
                "Ora de redeschidere a trecut deja.", code="INVALID_TIME_RANGE"
            )
        return value

    def _announce_reopening(
        self, incident: Incident, facility: Facility, reopen_from: datetime
    ) -> int:
        """Notificare (categoria `reopening`) pentru titularii rezervărilor anulate
        de blocare din orele redeschise. Întoarce câte persoane au fost anunțate."""
        start = max(reopen_from, now_local())
        cancelled = self.bookings.list_cancelled_overlapping(
            facility.id, start, incident.end_time, CancellationSource.MAINTENANCE
        )
        users = sorted({b.user_id for b in cancelled})
        for user_id in users:
            notification = Notification(
                user_id=user_id,
                category=NotificationCategory.REOPENING,
                title=f"{facility.name} s-a redeschis mai devreme",
                body=(
                    f"{facility.name} este din nou disponibilă de la "
                    f"{reopen_from:%d.%m.%Y, %H:%M}. Rezervarea anulată nu se "
                    "reactivează, dar poți rezerva din nou dacă intervalul este "
                    "liber."
                ),
                incident_id=incident.id,
            )
            self.db.add(notification)
            # Pe aceleași canale ca anunțul blocării.
            self.deliveries.enqueue(
                notification, incident.notify_channels, incident.code
            )
            self.audit.record(
                AuditEventType.NOTIFICATION_SENT,
                "Notificare despre redeschidere",
                actor_id=None,
                description=f"{incident.code} · facilitatea s-a redeschis anticipat",
                result="Trimisă în aplicație",
                reference=incident.code,
                target_user_id=user_id,
                facility_id=facility.id,
                incident_id=incident.id,
            )
        self.db.flush()
        return len(users)

    def _offer_freed_places(
        self, facility: Facility, start: datetime, end: datetime
    ) -> int:
        """Oferă locurile din orele redeschise celor care le așteaptă."""
        step = timedelta(minutes=get_settings().slot_minutes)
        waiting = self.waitlist.count_open_by_slot(facility.id, start, end)
        offers = WaitlistOffers(self.db)
        return sum(
            offers.offer_freed_slot(facility.id, slot_start, slot_start + step)
            for slot_start in sorted(waiting)
        )

    @staticmethod
    def _reopen_summary(announced: int, offers: int) -> str:
        """„Redeschisă · 2 persoane anunțate · 1 ofertă din lista de așteptare”."""
        parts = ["Redeschisă"]
        if announced:
            parts.append(
                "1 persoană anunțată"
                if announced == 1
                else f"{announced} persoane anunțate"
            )
        if offers:
            parts.append(
                "1 ofertă din lista de așteptare"
                if offers == 1
                else f"{offers} oferte din lista de așteptare"
            )
        return " · ".join(parts)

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
        waiting = self.waitlist.waiting_user_ids(facility.id, max(start, now), end)
        return Impact(
            facility=facility,
            start=start,
            end=end,
            bookings=bookings,
            waiting_user_ids=waiting,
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
