"""KAN-49: anunțurile despre rezervări, în aplicație și pe e-mail.

Fiecare anunț este o notificare în aplicație plus o livrare pe e-mail, adăugate în
ACEEAȘI tranzacție cu acțiunea (nu se face commit aici). E-mailul pleacă după
commit, din procesul din fundal (coada KAN-84, cu reîncercări): o rezervare nu
eșuează niciodată pentru că serverul de e-mail nu răspunde.

- `confirmed`  – rezervarea gratuită creată (cele cu preț primesc e-mailul cu
  chitanța la plată, care este confirmarea lor) și mutarea din lista de așteptare;
- `cancelled`  – anularea de către titular (sau de un administrator, din același
  endpoint), cu rambursarea, dacă a existat;
- `send_due_reminders` – reminderul, cu `reminder_lead_minutes` înainte de
  începutul rezervării, o singură dată pe rezervare.
"""

import logging
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import now_local
from app.models import Booking, Notification, NotificationCategory, Refund
from app.repositories.booking_repository import BookingRepository
from app.services.notification_delivery_service import NotificationDeliveryService

logger = logging.getLogger(__name__)

# Câte remindere trimite o rundă a procesului din fundal.
REMINDER_BATCH = 100


def booking_code(booking: Booking) -> str:
    """Codul rezervării (ca `BookingService.code`; copiat ca să evităm importul
    circular: BookingService folosește acest modul)."""
    return f"USV-{booking.start_time:%m%d}-{booking.id}"


def _when(booking: Booking) -> str:
    """„Sala de sport, Corp E · 08.01.2030, 10:00–11:00”."""
    place = booking.facility.name
    if booking.facility.location:
        place += f", {booking.facility.location}"
    return f"{place} · {booking.start_time:%d.%m.%Y, %H:%M}–{booking.end_time:%H:%M}"


def _lei(amount) -> str:
    """Suma în lei, cu virgulă la zecimale (ca în restul aplicației)."""
    return f"{amount:.2f} lei".replace(".", ",")


class BookingNotices:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.settings = get_settings()
        self.deliveries = NotificationDeliveryService(db)

    # ---------- confirmarea ----------
    def confirmed(self, booking: Booking, replaced: Booking | None = None) -> None:
        """Confirmarea unei rezervări active (nouă sau mutată din lista de
        așteptare)."""
        code = booking_code(booking)
        deadline = booking.start_time - timedelta(
            hours=self.settings.min_cancel_notice_hours
        )
        lines = [f"{_when(booking)}."]
        if replaced is not None:
            title = f"Rezervarea ta a fost mutată ({code})"
            lines.append(
                f"Intervalul vechi, {replaced.start_time:%d.%m.%Y, %H:%M}–"
                f"{replaced.end_time:%H:%M}, a fost eliberat."
            )
        else:
            title = f"Rezervarea {code} este confirmată"
            if not booking.price:
                lines.append("Rezervarea este gratuită.")
        lines.append(f"Poți anula gratuit până la {deadline:%d.%m.%Y, %H:%M}.")
        self._notify(booking, NotificationCategory.BOOKING_CONFIRMATION, title, lines)

    # ---------- anularea ----------
    def cancelled(
        self, booking: Booking, refund: Refund | None, *, by_admin: bool, unpaid: bool
    ) -> None:
        """Anularea făcută din `POST /bookings/{id}/cancel` (titular sau admin)."""
        code = booking_code(booking)
        if by_admin:
            title = f"Rezervarea {code} a fost anulată de administrator"
        else:
            title = f"Rezervarea {code} a fost anulată"
        lines = [f"{_when(booking)}."]
        if booking.cancel_reason:
            lines.append(f"Motiv: {booking.cancel_reason.rstrip('.')}.")
        if refund is not None:
            lines.append(
                f"Plata de {_lei(refund.amount)} a fost rambursată integral; banii "
                "ajung pe card în câteva zile lucrătoare."
            )
        elif unpaid:
            lines.append("Plata nu fusese efectuată, deci nu ți s-a încasat nimic.")
        lines.append("Poți alege oricând alt interval din calendar.")
        self._notify(booking, NotificationCategory.CANCELLATION, title, lines)

    # ---------- reminderul ----------
    def send_due_reminders(self, limit: int = REMINDER_BATCH) -> int:
        """Remindere pentru rezervările care încep curând; face commit.
        Întoarce câte remindere a pus în coadă.

        Job-ul programat (KAN-51): rulează la fiecare rundă a procesului din
        fundal, deci reminderul pleacă la cel mult un interval al procesului
        (implicit 15 s) după momentul stabilit (`reminder_lead_minutes` înainte de
        început). Fiecare rezervare are propriul punct de salvare: o rezervare cu
        o problemă este scrisă în log și reîncercată la runda următoare, fără să
        oprească reminderele celorlalte.
        """
        now = now_local()
        lead = timedelta(minutes=self.settings.reminder_lead_minutes)
        due = BookingRepository(self.db).lock_reminders_due(now, lead, limit)
        sent = 0
        for booking in due:
            try:
                with self.db.begin_nested():
                    self._remind(booking, now)
                sent += 1
            except Exception:  # noqa: BLE001 – celelalte remindere continuă
                logger.exception(
                    "Reminderul rezervării %s nu a putut fi pregătit.", booking.id
                )
        self.db.commit()
        return sent

    def _remind(self, booking: Booking, now: datetime) -> None:
        """Reminderul unei rezervări (fără commit)."""
        booking.reminder_sent_at = now
        code = booking_code(booking)
        title = f"Reminder: {booking.facility.name} la {booking.start_time:%H:%M}"
        lines = [
            f"Rezervarea {code} începe curând: {_when(booking)}.",
            "Dacă nu mai poți ajunge, anunță din aplicație, ca locul să poată fi "
            "folosit de altcineva.",
        ]
        self._notify(booking, NotificationCategory.REMINDER, title, lines)

    # ---------- comun ----------
    def _notify(
        self,
        booking: Booking,
        category: NotificationCategory,
        title: str,
        lines: list[str],
    ) -> Notification:
        """Notificarea în aplicație + livrarea pe e-mail (fără commit)."""
        notification = Notification(
            user_id=booking.user_id,
            category=category,
            title=title[:150],
            body="\n".join(lines),
            booking_id=booking.id,
        )
        self.db.add(notification)
        self.deliveries.enqueue(notification, ["email"], booking_code(booking))
        return notification
