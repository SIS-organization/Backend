"""KAN-84: livrarea notificărilor pe SMS / e-mail / push și reîncercarea.

Fluxul unei livrări:
  1. `enqueue()` – la crearea notificării (ex. o blocare anulează rezervări) se
     adaugă câte o livrare `queued` pentru fiecare canal extern ales, în ACEEAȘI
     tranzacție cu notificarea. Nu se trimite nimic înainte de commit: dacă acțiunea
     eșuează, nu pleacă nicio alertă despre ceva ce nu s-a întâmplat.
  2. `process_due()` – procesul din fundal (vezi `notification_worker.py`) ia
     livrările scadente și le trimite. La eșec, livrarea trece în `retrying`, cu
     următoarea încercare după 1, 5, 15, apoi 60 de minute; după
     `notification_max_attempts` încercări devine `failed` (și apare în jurnal).
  3. `retry()` – „Reîncearcă acum” din administrare: trimite imediat o livrare
     neajunsă la destinatar; o livrare deja trimisă dă 409.

O alertă întârziată sau retrimisă NU modifică nimic altceva: blocarea, anulările
și restituirea cotelor rămân exact cum au fost aplicate.
"""

from collections.abc import Iterable
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ConflictError, NotFoundError
from app.core.time import now_local
from app.models import (
    AuditEventType,
    Booking,
    DeliveryStatus,
    Incident,
    Notification,
    NotificationCategory,
    NotificationDelivery,
    User,
)
from app.repositories.notification_delivery_repository import (
    DeliveryFilters,
    NotificationDeliveryRepository,
)
from app.schemas.notification_delivery import NotificationDeliveryOut
from app.services.admin_notifications import notify_admins
from app.services.audit_service import AuditService
from app.services.notification_preferences_service import (
    NotificationPreferencesService,
)
from app.services.notification_senders import (
    CHANNEL_LABEL,
    DeliveryError,
    Sender,
    get_sender,
)

# Canalele livrate prin furnizori externi; `in_app` este notificarea însăși.
EXTERNAL_CHANNELS = ("sms", "email", "push")
# Pauzele dintre încercările automate (după a 1-a, a 2-a, a 3-a, apoi mereu 60 min).
RETRY_DELAYS = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(minutes=60),
)
# Câte livrări trimite o rundă a procesului din fundal.
BATCH_SIZE = 100
# Lungimea coloanei `last_error`.
_ERROR_LIMIT = 300


def retry_delay(attempts: int) -> timedelta:
    """Pauza după `attempts` încercări eșuate (1 → 1 min, 2 → 5 min, …)."""
    return RETRY_DELAYS[min(max(attempts, 1), len(RETRY_DELAYS)) - 1]


class NotificationDeliveryService:
    def __init__(self, db: Session, sender: Sender | None = None) -> None:
        self.db = db
        self.deliveries = NotificationDeliveryRepository(db)
        self.audit = AuditService(db)
        self.sender = sender or get_sender()
        # Preferințele destinatarilor (KAN-52), citite o singură dată fiecare.
        self.preferences = NotificationPreferencesService(db)

    # ---------- coada ----------
    def enqueue(
        self,
        notification: Notification,
        channels: Iterable[str],
        reference: str | None,
    ) -> list[NotificationDelivery]:
        """Câte o livrare `queued` pentru fiecare canal extern (fără duplicate).

        Nu face commit și nu trimite nimic: livrările pleacă după commit, din
        procesul din fundal. Canalele necunoscute și `in_app` sunt ignorate.
        E-mailul se sare dacă destinatarul l-a oprit pentru această categorie
        (KAN-52); incidentele urgente pleacă oricum.
        """
        now = now_local()
        added = []
        for channel in dict.fromkeys(channels):
            if channel not in EXTERNAL_CHANNELS:
                continue
            if channel == "email" and not self.preferences.email_allowed(
                notification.user_id, notification.category
            ):
                continue
            added.append(
                self.deliveries.add(
                    NotificationDelivery(
                        notification=notification,
                        channel=channel,
                        status=DeliveryStatus.QUEUED,
                        reference=reference,
                        attempts=0,
                        next_attempt_at=now,
                    )
                )
            )
        return added

    def process_due(self, limit: int = BATCH_SIZE) -> int:
        """Trimite livrările scadente și face commit. Întoarce câte a încercat."""
        now = now_local()
        due = self.deliveries.lock_due(now, limit)
        for delivery in due:
            self._attempt(delivery, now)
        self.db.commit()
        return len(due)

    # ---------- administrare ----------
    def list_page(
        self, filters: DeliveryFilters, page: int, page_size: int
    ) -> tuple[list[NotificationDelivery], int, int]:
        """(livrări, total după filtre, câte nu au ajuns încă la destinatar)."""
        items, total = self.deliveries.list_page(filters, page, page_size)
        return items, total, self.deliveries.count_pending()

    def get(self, delivery_id: int) -> NotificationDelivery:
        delivery = self.deliveries.get(delivery_id)
        if delivery is None:
            raise NotFoundError("Livrarea nu există.")
        return delivery

    def retry(self, admin: User, delivery_id: int) -> NotificationDelivery:
        """„Reîncearcă acum”: o încercare imediată, înregistrată în jurnal.

        Livrarea este blocată pe durata încercării, ca două apăsări simultane sau
        procesul din fundal să nu trimită aceeași alertă de două ori.
        """
        delivery = self.deliveries.get_for_update(delivery_id)
        if delivery is None:
            raise NotFoundError("Livrarea nu există.")
        if delivery.status in (DeliveryStatus.SENT, DeliveryStatus.DELIVERED):
            raise ConflictError(
                "Notificarea a fost deja livrată.", code="ALREADY_DELIVERED"
            )
        was_failed = delivery.status == DeliveryStatus.FAILED
        ok = self._attempt(delivery, now_local(), was_failed=was_failed)
        label = CHANNEL_LABEL.get(delivery.channel, delivery.channel)
        self.audit.record(
            AuditEventType.NOTIFICATION_RETRIED,
            "Notificare retrimisă",
            actor_id=admin.id,
            description=f"{delivery.reference or 'Notificare'} · {label}",
            result="Trimisă" if ok else "Eșuată din nou",
            reference=delivery.reference,
            target_user_id=delivery.notification.user_id,
            facility_id=self._facility_id(delivery.notification),
            incident_id=delivery.notification.incident_id,
        )
        self.db.commit()
        return delivery

    # ---------- trimiterea ----------
    def _attempt(
        self,
        delivery: NotificationDelivery,
        now: datetime,
        *,
        was_failed: bool = False,
    ) -> bool:
        """O încercare de trimitere; actualizează starea. Întoarce dacă a reușit.

        La eșec, livrarea trece în `retrying` (sau `failed` după ultima încercare
        permisă). O livrare deja `failed`, reîncercată manual fără succes, rămâne
        `failed`: nu reintră singură în coadă.
        """
        delivery.attempts += 1
        try:
            self.sender.send(delivery)
        except DeliveryError as error:
            delivery.last_error = str(error)[:_ERROR_LIMIT] or "Eroare necunoscută."
            # Fără alte încercări automate după ultima permisă; o livrare deja
            # eșuată rămâne eșuată (administratorul poate încerca din nou).
            limit = get_settings().notification_max_attempts
            if was_failed or delivery.attempts >= limit:
                self._mark_failed(delivery)
            else:
                delivery.status = DeliveryStatus.RETRYING
                delivery.next_attempt_at = now + retry_delay(delivery.attempts)
            return False
        delivery.status = DeliveryStatus.SENT
        delivery.sent_at = now
        delivery.next_attempt_at = None
        delivery.last_error = None
        return True

    def _mark_failed(self, delivery: NotificationDelivery) -> None:
        """Fără alte încercări automate; intrare „Notificare eșuată” în jurnal
        (doar la prima trecere în `failed`, nu la fiecare reîncercare manuală)."""
        first_time = delivery.status != DeliveryStatus.FAILED
        delivery.status = DeliveryStatus.FAILED
        delivery.next_attempt_at = None
        if not first_time:
            return
        label = CHANNEL_LABEL.get(delivery.channel, delivery.channel)
        self.audit.record(
            AuditEventType.NOTIFICATION_FAILED,
            "Notificare eșuată",
            actor_id=None,
            description=(
                f"{delivery.reference or 'Notificare'} · {label} · "
                f"{delivery.attempts} încercări · {delivery.last_error}"
            ),
            result="Necesită reîncercare manuală",
            reference=delivery.reference,
            target_user_id=delivery.notification.user_id,
            facility_id=self._facility_id(delivery.notification),
            incident_id=delivery.notification.incident_id,
        )
        # Administratorii o văd și în clopoțel (o singură dată, ca intrarea din jurnal).
        recipient = delivery.notification.user
        notify_admins(
            self.db,
            NotificationCategory.DELIVERY_FAILED,
            f"Notificare nelivrată: {delivery.reference or 'Notificare'} · {label}",
            f"{recipient.first_name} {recipient.last_name} · {delivery.attempts} "
            f"încercări · {delivery.last_error}. Poți reîncerca din Jurnal și "
            "notificări.",
        )

    def _facility_id(self, notification: Notification) -> int | None:
        """Facilitatea notificării (din intervenție sau rezervare), pentru jurnal."""
        if notification.incident_id is not None:
            incident = self.db.get(Incident, notification.incident_id)
            if incident is not None:
                return incident.facility_id
        if notification.booking_id is not None:
            booking = self.db.get(Booking, notification.booking_id)
            if booking is not None:
                return booking.facility_id
        return None

    @staticmethod
    def present(delivery: NotificationDelivery) -> NotificationDeliveryOut:
        """Forma din Swagger (`NotificationDelivery`)."""
        return NotificationDeliveryOut(
            id=delivery.id,
            notification_id=delivery.notification_id,
            channel=delivery.channel,
            status=delivery.status,
            reference=delivery.reference,
            attempts=delivery.attempts,
            last_error=delivery.last_error,
            next_attempt_at=delivery.next_attempt_at,
            created_at=delivery.created_at,
        )
