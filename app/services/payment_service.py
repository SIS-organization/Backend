"""Plățile văzute de administrator și rambursările.

- `GET /admin/payments`: plățile campusului, cu filtre, căutare și totaluri;
- `GET /admin/payments/{id}`: o plată, cu rambursările și istoricul din jurnal;
- `POST /admin/payments/{id}/refund`: rambursare manuală, cu motiv obligatoriu;
- `GET /admin/payments/export`: plățile ca CSV, XLSX sau PDF.

Rambursări automate: anularea unei rezervări de către administrator, de o închidere
de mentenanță sau de o activitate USV rambursează integral plata ei
(`refund_for_cancellation`), în aceeași tranzacție cu anularea. O plată încă
neîncasată (`pending` / `failed`) se anulează odată cu rezervarea, fără rambursare.

Procesatorul de plăți este simulat: o rambursare reușește imediat (`succeeded`).
Rambursarea este mereu integrală, iar o plată nu poate fi rambursată de două ori:
plata este blocată (`SELECT … FOR UPDATE`) cât timp se verifică și se modifică.
"""

from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.csv_export import csv_bytes
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.time import now_local, to_api
from app.models import (
    AuditEventType,
    Booking,
    Notification,
    NotificationCategory,
    Payment,
    PaymentStatus,
    Refund,
    RefundStatus,
    User,
)
from app.models.enums import CancellationSource
from app.repositories.audit_log_repository import AuditLogRepository
from app.repositories.payment_repository import (
    OPEN_STATUSES,
    PaymentFilters,
    PaymentRepository,
)
from app.schemas.payment import (
    AdminPaymentDetails,
    CardOut,
    PaymentFacility,
    PaymentOut,
    PaymentSlot,
    PaymentSummaryOut,
    PaymentTotals,
    PaymentUser,
    RefundOut,
    money,
)
from app.services.audit_service import AuditService
from app.services.booking_service import BookingService
from app.services.notification_delivery_service import NotificationDeliveryService
from app.services.payment_files import payments_pdf, payments_xlsx

# Exportul are o limită, ca o cerere să nu poată încărca toate plățile în memorie.
EXPORT_LIMIT = 10_000
# Cea mai lungă perioadă a unui export (un an).
MAX_EXPORT_DAYS = 366

CSV_TYPE = "text/csv; charset=utf-8"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF_TYPE = "application/pdf"

STATUS_LABELS = {
    PaymentStatus.PENDING: "În așteptare",
    PaymentStatus.SUCCEEDED: "Plătită",
    PaymentStatus.FAILED: "Card refuzat",
    PaymentStatus.EXPIRED: "Expirată",
    PaymentStatus.CANCELLED: "Anulată",
    PaymentStatus.REFUNDED: "Rambursată",
}
TIER_LABELS = {"reduced": "Preț redus", "full": "Preț întreg"}
EXPORT_HEADER = [
    "Chitanță",
    "Rezervare",
    "Persoană",
    "Facilitate",
    "Interval",
    "Tarif",
    "Sumă (lei)",
    "Status",
    "Plătită la",
    "Rambursat (lei)",
]

# De ce se face rambursarea, în jurnal și în notificare.
_SOURCE_TEXT = {
    CancellationSource.USER: "anulare de către utilizator",
    CancellationSource.ADMINISTRATOR: "anulare de către administrator",
    CancellationSource.MAINTENANCE: "închidere de mentenanță",
    CancellationSource.UNIVERSITY_ACTIVITY: "activitate USV",
    CancellationSource.SYSTEM: "anulare automată",
}


def lei(value: Decimal) -> str:
    """„15,00 lei” (formatul românesc, cu virgulă)."""
    return f"{value:.2f}".replace(".", ",") + " lei"


class PaymentService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.payments = PaymentRepository(db)
        self.audit = AuditService(db)

    # ---------- prezentare ----------
    @staticmethod
    def present(payment: Payment) -> PaymentOut:
        """Forma din Swagger (`Payment`)."""
        booking = payment.booking
        card = None
        if payment.card_brand or payment.card_last4:
            card = CardOut(brand=payment.card_brand, last4=payment.card_last4)
        return PaymentOut(
            id=payment.id,
            booking_id=booking.id,
            booking_code=BookingService.code(booking),
            facility=PaymentFacility(
                id=booking.facility.id, name=booking.facility.name
            ),
            slot=PaymentSlot(start_time=booking.start_time, end_time=booking.end_time),
            user=PaymentUser(
                id=payment.user.id,
                name=f"{payment.user.first_name} {payment.user.last_name}",
                role=payment.user.role,
            ),
            price_tier=payment.price_tier,
            amount=money(payment.amount),
            status=payment.status,
            card=card,
            failure_code=payment.failure_code,
            failure_message=payment.failure_message,
            attempts=payment.attempts,
            expires_at=payment.expires_at,
            paid_at=payment.paid_at,
            refunded_amount=money(payment.refunded_amount)
            if payment.refunded_amount
            else None,
            refunds=[PaymentService.present_refund(r) for r in payment.refunds],
            receipt_number=payment.receipt_number,
            created_at=payment.created_at,
        )

    @staticmethod
    def present_refund(refund: Refund) -> RefundOut:
        return RefundOut(
            id=refund.id,
            payment_id=refund.payment_id,
            amount=money(refund.amount),
            initiated_by=refund.initiated_by,
            reason=refund.reason,
            status=refund.status,
            created_at=refund.created_at,
            completed_at=refund.completed_at,
        )

    @staticmethod
    def summary(payment: Payment | None) -> PaymentSummaryOut | None:
        """Plata, pe scurt, în interiorul unei rezervări (Swagger: PaymentSummary)."""
        if payment is None:
            return None
        return PaymentSummaryOut(
            id=payment.id,
            status=payment.status,
            amount=money(payment.amount),
            paid_at=payment.paid_at,
            refunded_amount=money(payment.refunded_amount)
            if payment.refunded_amount
            else None,
        )

    # ---------- lista și detaliile ----------
    def list_page(
        self, filters: PaymentFilters, page: int, page_size: int
    ) -> tuple[list[PaymentOut], int, PaymentTotals]:
        """(plățile paginii, totalul după filtre, totalurile de bani după filtre)."""
        items, total = self.payments.list_page(filters, page, page_size)
        collected, refunded = self.payments.totals(filters)
        totals = PaymentTotals(
            collected=money(collected),
            refunded=money(refunded),
            net=money(collected - refunded),
        )
        return [self.present(p) for p in items], total, totals

    def details(self, payment_id: int) -> AdminPaymentDetails:
        """Plata, cu rambursările și istoricul rezervării din jurnal."""
        payment = self.payments.get(payment_id)
        if payment is None:
            raise NotFoundError(f"Plata {payment_id} nu există.")
        out = self.present(payment)
        history = AuditLogRepository(self.db).list_for_reference(out.booking_code)
        return AdminPaymentDetails(
            **{name: getattr(out, name) for name in PaymentOut.model_fields},
            history=[AuditService.present(entry) for entry in history],
        )

    # ---------- rambursarea manuală ----------
    def refund(self, admin: User, payment_id: int, reason: str) -> PaymentOut:
        """Rambursare integrală a unei plăți încasate, fără anularea rezervării.
        Titularul primește o notificare (în aplicație și pe e-mail)."""
        payment = self.payments.get_for_update(payment_id)
        if payment is None:
            raise NotFoundError(f"Plata {payment_id} nu există.")
        if payment.status != PaymentStatus.SUCCEEDED:
            raise ConflictError(
                "Plata nu poate fi rambursată: nu este încasată sau a fost deja "
                "rambursată.",
                code="PAYMENT_NOT_REFUNDABLE",
                extensions={"status": payment.status.value},
            )
        refund = self._refund(
            payment, CancellationSource.ADMINISTRATOR, admin.id, reason
        )
        code = BookingService.code(payment.booking)
        notification = Notification(
            user_id=payment.user_id,
            category=NotificationCategory.PAYMENT_REFUND,
            title=f"Plata pentru {code} a fost rambursată",
            body=(
                f"Ți-am rambursat integral {lei(refund.amount)} pentru rezervarea "
                f"{code} ({payment.booking.facility.name}, "
                f"{payment.booking.start_time:%d.%m.%Y, %H:%M}). Motiv: "
                f"{reason.rstrip('.')}. Rezervarea rămâne valabilă."
            ),
            booking_id=payment.booking_id,
        )
        self.db.add(notification)
        NotificationDeliveryService(self.db).enqueue(notification, ["email"], code)
        self.db.commit()
        return self.present(self.payments.get(payment_id))

    # ---------- rambursarea la anulare ----------
    def refund_for_cancellation(
        self,
        booking: Booking,
        source: CancellationSource,
        actor_id: int | None,
        reason: str,
    ) -> Refund | None:
        """Rambursarea integrală când rezervarea este anulată (fără commit).

        Plată încasată → rambursare; plată neîncasată → anulată; fără plată → nimic.
        Întoarce rambursarea creată (sau `None`).
        """
        payment = self.payments.get_by_booking_for_update(booking.id)
        if payment is None:
            return None
        if payment.status in OPEN_STATUSES:
            payment.status = PaymentStatus.CANCELLED
            payment.expires_at = None
            return None
        if payment.status != PaymentStatus.SUCCEEDED:
            return None
        return self._refund(payment, source, actor_id, reason)

    def refundable(self, bookings: Iterable[Booking]) -> tuple[int, Decimal]:
        """Câte plăți s-ar rambursa la anularea rezervărilor și suma lor
        (pentru previzualizări; nu modifică nimic)."""
        payments = self.payments.by_bookings(b.id for b in bookings)
        paid = [p for p in payments.values() if p.status == PaymentStatus.SUCCEEDED]
        return len(paid), sum((p.amount for p in paid), Decimal(0))

    def _refund(
        self,
        payment: Payment,
        source: CancellationSource,
        actor_id: int | None,
        reason: str,
    ) -> Refund:
        """Rambursează integral plata (procesator simulat: reușește imediat) și
        scrie în jurnal. Plata trebuie să fie deja blocată."""
        now = now_local()
        refund = self.payments.add_refund(
            Refund(
                # Prin relație, ca lista `payment.refunds` să includă rambursarea.
                payment=payment,
                amount=payment.amount,
                initiated_by=source,
                actor_user_id=actor_id,
                reason=reason[:300],
                status=RefundStatus.SUCCEEDED,
                completed_at=now,
            )
        )
        payment.status = PaymentStatus.REFUNDED
        payment.refunded_amount = payment.amount
        code = BookingService.code(payment.booking)
        self.audit.record(
            AuditEventType.PAYMENT_REFUNDED,
            "Plată rambursată",
            actor_id=actor_id,
            description=(
                f"{code} · {lei(payment.amount)} · {_SOURCE_TEXT[source]} · "
                f"{reason.rstrip('.')}"
            ),
            result="Rambursată integral",
            reference=code,
            target_user_id=payment.user_id,
            facility_id=payment.booking.facility_id,
        )
        self.db.flush()
        return refund

    # ---------- exportul ----------
    def export_file(
        self, filters: PaymentFilters, export_format: str
    ) -> tuple[bytes, str]:
        """Plățile filtrate ca fișier: (conținut, tipul MIME)."""
        self._validate_period(filters.date_from, filters.date_to)
        rows = [
            self._export_row(p) for p in self.payments.list_all(filters, EXPORT_LIMIT)
        ]
        collected, refunded = self.payments.totals(filters)
        if export_format == "csv":
            footer = [
                [],
                ["Încasat (lei)", f"{collected:.2f}"],
                ["Rambursat (lei)", f"{refunded:.2f}"],
                ["Net (lei)", f"{collected - refunded:.2f}"],
            ]
            text_rows = [[str(v) for v in row] for row in rows]
            return csv_bytes(EXPORT_HEADER, text_rows + footer), CSV_TYPE
        period = f"{filters.date_from:%d.%m.%Y} – {filters.date_to:%d.%m.%Y}"
        if export_format == "xlsx":
            return (
                payments_xlsx(EXPORT_HEADER, rows, period, collected, refunded),
                XLSX_TYPE,
            )
        return payments_pdf(EXPORT_HEADER, rows, period, collected, refunded), PDF_TYPE

    @staticmethod
    def _export_row(payment: Payment) -> list:
        """Un rând de export (numerele rămân numere, pentru Excel)."""
        booking = payment.booking
        start = to_api(booking.start_time)
        paid = to_api(payment.paid_at)
        return [
            payment.receipt_number or "",
            BookingService.code(booking),
            f"{payment.user.first_name} {payment.user.last_name}",
            booking.facility.name,
            f"{start:%d.%m.%Y %H:%M}–{booking.end_time:%H:%M}",
            TIER_LABELS[payment.price_tier.value],
            payment.amount,
            STATUS_LABELS[payment.status],
            f"{paid:%d.%m.%Y %H:%M}" if paid else "",
            payment.refunded_amount,
        ]

    @staticmethod
    def _validate_period(date_from: date | None, date_to: date | None) -> None:
        """`from` și `to` sunt obligatorii, în ordine, pe cel mult un an."""
        if date_from is None or date_to is None:
            raise AppError(
                "Perioada (`from`, `to`) este obligatorie.", code="VALIDATION_ERROR"
            )
        if date_to < date_from:
            raise AppError(
                "Data `to` nu poate fi înaintea datei `from`.", code="VALIDATION_ERROR"
            )
        if (date_to - date_from).days + 1 > MAX_EXPORT_DAYS:
            raise AppError(
                f"Perioada poate avea cel mult {MAX_EXPORT_DAYS} de zile.",
                code="VALIDATION_ERROR",
            )
