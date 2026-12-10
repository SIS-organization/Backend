"""Plata rezervărilor de către utilizatori.

- `GET /bookings/price-quote`: cât ar costa o rezervare (preț redus sau întreg);
- `GET /payments`, `GET /payments/{id}`: plățile proprii;
- `POST /payments/{id}/confirm`: plata cu tokenul cardului (procesator simulat);
- `GET /payments/{id}/receipt`: chitanța PDF a unei plăți încasate;
- `expire_due()`: anularea automată a rezervărilor neplătite la timp (procesul
  din fundal o rulează la fiecare rundă).

Reguli de siguranță:
- fiecare utilizator vede și plătește doar plățile lui (altfel 404, fără să afle
  dacă plata există);
- plata este blocată (`SELECT … FOR UPDATE`) cât timp se încasează: două confirmări
  simultane nu încasează de două ori, iar anularea automată nu o atinge;
- `Idempotency-Key`: același key retrimis după o plată reușită întoarce plata, fără
  o a doua încasare;
- cel mult `payment_max_attempts` încercări (carduri refuzate) per plată (429);
- datele cardului nu trec prin server: doar tokenul, marca și ultimele 4 cifre.
"""

from datetime import datetime

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.time import now_local
from app.models import (
    AuditEventType,
    BookingStatus,
    Facility,
    Notification,
    NotificationCategory,
    Payment,
    PaymentStatus,
    User,
)
from app.models.enums import CancellationSource
from app.repositories.payment_repository import OPEN_STATUSES, PaymentRepository
from app.schemas.payment import PaymentOut, PriceQuoteOut, money
from app.services.audit_service import AuditService
from app.services.booking_service import BookingService
from app.services.notification_delivery_service import NotificationDeliveryService
from app.services.payment_files import receipt_pdf
from app.services.payment_processor import CardDeclinedError, get_processor
from app.services.payment_service import TIER_LABELS, PaymentService, lei
from app.services.pricing_service import quote
from app.services.waitlist_offers import WaitlistOffers

# Câte plăți expirate anulează o rundă a procesului din fundal.
EXPIRE_BATCH = 100
EXPIRED_REASON = "Plata nu a fost finalizată la timp."


class PaymentFlowService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.payments = PaymentRepository(db)
        self.audit = AuditService(db)
        self.settings = get_settings()

    # ---------- prețul ----------
    def price_quote(
        self, user: User, facility: Facility, start: datetime
    ) -> PriceQuoteOut:
        """Prețul unei rezervări noi la `start` (ora locală), fără să rezerve."""
        q = quote(self.db, user, facility, start)
        return PriceQuoteOut(
            facility_id=facility.id,
            start_time=start,
            price_tier=q.tier,
            price=money(q.amount),
            full_price=money(q.full_price),
            reduced_price=money(q.reduced_price)
            if q.reduced_price is not None
            else None,
            reduced_remaining=q.reduced_remaining,
            payment_timeout_minutes=self.settings.payment_timeout_minutes,
            note=q.note,
        )

    # ---------- citire ----------
    def list_mine(
        self, user: User, status: PaymentStatus | None, page: int, page_size: int
    ) -> tuple[list[PaymentOut], int]:
        items, total = self.payments.list_for_user(user.id, status, page, page_size)
        return [PaymentService.present(p) for p in items], total

    def get_mine(self, user: User, payment_id: int) -> Payment:
        """Plata utilizatorului (404 și pentru plata altcuiva)."""
        payment = self.payments.get(payment_id)
        if payment is None or payment.user_id != user.id:
            raise NotFoundError(f"Plata {payment_id} nu există.")
        return payment

    def receipt(self, user: User, payment_id: int) -> tuple[bytes, str]:
        """Chitanța PDF: (conținut, numele fișierului). Doar pentru plăți încasate."""
        payment = self.get_mine(user, payment_id)
        if payment.status not in (PaymentStatus.SUCCEEDED, PaymentStatus.REFUNDED):
            raise ConflictError(
                "Plata nu este încasată, deci nu are chitanță.",
                code="PAYMENT_NOT_COMPLETED",
            )
        out = PaymentService.present(payment)
        name = f"chitanta-{payment.receipt_number or payment.id}.pdf"
        return receipt_pdf(out, payment.booking.facility.location), name

    # ---------- plata ----------
    def confirm(
        self,
        user: User,
        payment_id: int,
        token: str,
        idempotency_key: str | None = None,
    ) -> Payment:
        """Încasează plata cu tokenul cardului. La succes rezervarea rămâne
        confirmată și se emite chitanța; la refuz → 402 (se poate încerca din nou
        până la expirare)."""
        payment = self.payments.get_for_update(payment_id)
        if payment is None or payment.user_id != user.id:
            raise NotFoundError(f"Plata {payment_id} nu există.")

        if payment.status == PaymentStatus.SUCCEEDED:
            if idempotency_key and payment.idempotency_key == idempotency_key:
                self.db.rollback()
                return self.get_mine(user, payment_id)  # aceeași cerere, retrimisă
            raise ConflictError(
                "Rezervarea este deja plătită.", code="PAYMENT_ALREADY_COMPLETED"
            )
        now = now_local()
        if payment.status in OPEN_STATUSES and payment.expires_at <= now:
            self._expire(payment)
            self.db.commit()
        if payment.status not in OPEN_STATUSES:
            raise ConflictError(
                "Timpul pentru plată a expirat sau rezervarea a fost anulată; "
                "intervalul a fost eliberat.",
                code="PAYMENT_EXPIRED",
                extensions={"status": payment.status.value},
            )
        if payment.attempts >= self.settings.payment_max_attempts:
            raise AppError(
                "Ai depășit numărul de încercări de plată pentru această rezervare.",
                code="PAYMENT_ATTEMPTS_EXCEEDED",
                status_code=429,
                title="Too Many Requests",
            )

        payment.attempts += 1
        code = BookingService.code(payment.booking)
        try:
            charge = get_processor().charge(token, payment.amount)
        except CardDeclinedError as declined:
            payment.status = PaymentStatus.FAILED
            payment.failure_code = declined.code
            payment.failure_message = declined.message
            self.audit.record(
                AuditEventType.PAYMENT_FAILED,
                "Plată refuzată",
                actor_id=user.id,
                description=f"{code} · {lei(payment.amount)} · {declined.message}",
                result="Refuzată",
                reference=code,
                target_user_id=user.id,
                facility_id=payment.booking.facility_id,
            )
            expires = payment.expires_at
            self.db.commit()
            raise AppError(
                f"{declined.message} Încearcă alt card.",
                code="PAYMENT_DECLINED",
                status_code=402,
                title="Payment Required",
                extensions={
                    "reason": declined.code,
                    "expiresAt": PaymentService.iso(expires),
                    "attemptsLeft": max(
                        0, self.settings.payment_max_attempts - payment.attempts
                    ),
                },
            ) from declined

        payment.status = PaymentStatus.SUCCEEDED
        payment.paid_at = now
        payment.expires_at = None
        payment.card_brand = charge.brand
        payment.card_last4 = charge.last4
        payment.failure_code = payment.failure_message = None
        payment.idempotency_key = idempotency_key
        payment.receipt_number = f"CH-{now:%Y}-{payment.id:06d}"
        booking = payment.booking
        self.audit.record(
            AuditEventType.PAYMENT_SUCCEEDED,
            "Plată încasată",
            actor_id=user.id,
            description=(
                f"{code} · {lei(payment.amount)} · "
                f"{TIER_LABELS[payment.price_tier.value]} · {charge.brand} "
                f"•••• {charge.last4}"
            ),
            result=f"Plătită · {payment.receipt_number}",
            reference=code,
            target_user_id=user.id,
            facility_id=booking.facility_id,
        )
        notification = Notification(
            user_id=user.id,
            category=NotificationCategory.PAYMENT_RECEIPT,
            title=f"Rezervarea {code} este plătită",
            body=(
                f"Am încasat {lei(payment.amount)} pentru {booking.facility.name}, "
                f"{booking.start_time:%d.%m.%Y, %H:%M}–{booking.end_time:%H:%M}. "
                f"Chitanța {payment.receipt_number} este disponibilă în aplicație."
            ),
            booking_id=booking.id,
        )
        self.db.add(notification)
        NotificationDeliveryService(self.db).enqueue(notification, ["email"], code)
        self.db.commit()
        return self.get_mine(user, payment_id)

    # ---------- expirarea ----------
    def expire_due(self, limit: int = EXPIRE_BATCH) -> int:
        """Anulează rezervările neplătite la timp și eliberează intervalele
        (oferite apoi listei de așteptare). Face commit; întoarce câte a anulat."""
        expired = self.payments.lock_expired(now_local(), limit)
        for payment in expired:
            self._expire(payment)
        self.db.commit()
        return len(expired)

    def _expire(self, payment: Payment) -> None:
        """O plată expirată: plata `expired`, rezervarea anulată de sistem, titularul
        anunțat, locul oferit listei de așteptare (fără commit)."""
        payment.status = PaymentStatus.EXPIRED
        payment.expires_at = None
        booking = payment.booking
        if booking.status != BookingStatus.CONFIRMED:
            return
        code = BookingService.code(booking)
        booking.status = BookingStatus.CANCELLED
        booking.cancelled_by = CancellationSource.SYSTEM
        booking.cancel_reason = EXPIRED_REASON
        self.audit.booking_cancelled(booking, code, actor=None)
        notification = Notification(
            user_id=booking.user_id,
            category=NotificationCategory.PAYMENT_EXPIRED,
            title=f"Rezervarea {code} a fost anulată",
            body=(
                f"{booking.facility.name}, {booking.start_time:%d.%m.%Y, %H:%M}–"
                f"{booking.end_time:%H:%M}: plata nu a fost finalizată în "
                f"{self.settings.payment_timeout_minutes} minute, așa că intervalul "
                "a fost eliberat. Nu ți s-a încasat nimic; poți rezerva din nou."
            ),
            booking_id=booking.id,
        )
        self.db.add(notification)
        NotificationDeliveryService(self.db).enqueue(notification, ["email"], code)
        WaitlistOffers(self.db).offer_freed_slot(
            booking.facility_id, booking.start_time, booking.end_time
        )
