"""KAN-80: rezervările campusului și lista de așteptare, văzute de administrator.

- `GET /admin/bookings`: filele Viitoare / Istoric / Anulate, cu căutare după
  nume sau cod, filtre și contoarele filelor;
- `GET /admin/bookings/{id}`: rezervarea cu istoricul ei și cota titularului;
- `POST /admin/bookings/{id}/cancel`: anularea administrativă – motiv obligatoriu,
  fără regula „cu 2 ore înainte”; titularul este notificat, cota se restituie,
  plata se rambursează integral, locul se oferă listei de așteptare, iar totul
  intră în jurnal (o tranzacție);
- `GET /admin/bookings/export`: fila ca fișier CSV;
- `GET /admin/waitlist`: cine așteaptă (informativ – nu este o rezervare).
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.csv_export import csv_bytes
from app.core.exceptions import ConflictError, NotFoundError
from app.core.time import now_local, to_api
from app.models import (
    AuditEventType,
    Booking,
    BookingStatus,
    Notification,
    NotificationCategory,
    Payment,
    User,
)
from app.models.enums import CancellationSource, UserRole
from app.repositories.audit_log_repository import AuditLogRepository
from app.repositories.booking_repository import (
    AdminBookingFilters,
    AdminBookingTab,
    BookingRepository,
)
from app.repositories.payment_repository import PaymentRepository
from app.repositories.waitlist_repository import (
    AdminWaitlistFilters,
    WaitlistRepository,
)
from app.schemas.admin_booking import (
    AdminBookingDetails,
    AdminBookingOut,
    AdminCancelResult,
    BookingCounts,
)
from app.schemas.booking import BookingOut
from app.schemas.payment import money
from app.schemas.waitlist import WaitlistEntryOut
from app.services.audit_service import AuditService
from app.services.booking_service import BookingService
from app.services.payment_service import PaymentService, lei
from app.services.quota_service import monthly_quota, uses_included_quota
from app.services.waitlist_offers import WaitlistOffers
from app.services.waitlist_service import WaitlistService

# Exportul are o limită, ca o cerere să nu poată încărca toate rezervările în memorie.
EXPORT_LIMIT = 10_000

_STATUS_LABELS = {
    BookingStatus.CONFIRMED: "Confirmată",
    BookingStatus.COMPLETED: "Finalizată",
    BookingStatus.CANCELLED: "Anulată",
}
_ROLE_LABELS = {
    UserRole.STUDENT: "Student",
    UserRole.PROFESSOR: "Cadru didactic",
    UserRole.EXTERNAL: "Public extern",
    UserRole.ADMINISTRATOR: "Administrator",
}
_CANCELLED_BY_LABELS = {
    CancellationSource.USER: "Utilizator",
    CancellationSource.ADMINISTRATOR: "Administrator",
    CancellationSource.MAINTENANCE: "Mentenanță",
    CancellationSource.UNIVERSITY_ACTIVITY: "Activitate USV",
    CancellationSource.SYSTEM: "Sistem",
}


@dataclass(frozen=True)
class BookingListing:
    """O pagină din filă, cu contoarele tuturor filelor."""

    items: list[AdminBookingOut]
    total: int
    counts: BookingCounts


class AdminBookingService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.bookings = BookingRepository(db)
        self.waitlist = WaitlistRepository(db)
        self.booking_rules = BookingService(db)
        self.audit = AuditService(db)
        self.payments = PaymentRepository(db)
        self.payment_service = PaymentService(db)

    # ---------- lista ----------
    def list_page(
        self,
        tab: AdminBookingTab,
        filters: AdminBookingFilters,
        page: int,
        page_size: int,
    ) -> BookingListing:
        items, total = self.bookings.list_admin(tab, filters, page, page_size)
        counts = {
            t.value: total if t is tab else self.bookings.count_admin(t, filters)
            for t in AdminBookingTab
        }
        waiting = self.waitlist.count_admin(
            AdminWaitlistFilters(
                q=filters.q,
                facility_id=filters.facility_id,
                user_id=filters.user_id,
                date_from=filters.date_from,
                date_to=filters.date_to,
            )
        )
        payments = self.payments.by_bookings(b.id for b in items)
        return BookingListing(
            items=[self.present(b, payments.get(b.id)) for b in items],
            total=total,
            counts=BookingCounts(**counts, waitlist=waiting),
        )

    def present(
        self, booking: Booking, payment: Payment | None = None
    ) -> AdminBookingOut:
        """Ca pentru titular, dar o rezervare confirmată încheiată e „Finalizată”,
        plus tariful, prețul și plata (dacă rezervarea are o plată)."""
        out = self.booking_rules.present(booking)
        ended = booking.end_time <= now_local()
        if booking.status == BookingStatus.CONFIRMED and ended:
            out = out.model_copy(update={"status": BookingStatus.COMPLETED})
        return AdminBookingOut(
            **{name: getattr(out, name) for name in BookingOut.model_fields},
            price_tier=payment.price_tier if payment else None,
            price=money(payment.amount) if payment else None,
            payment=PaymentService.summary(payment),
        )

    # ---------- detaliile ----------
    def details(self, booking_id: int) -> AdminBookingDetails:
        booking = self.bookings.get(booking_id)
        if booking is None:
            raise NotFoundError(f"Rezervarea {booking_id} nu există.")
        code = BookingService.code(booking)
        history = AuditLogRepository(self.db).list_for_reference(code)
        uses_quota = uses_included_quota(booking.user)
        out = self.present(
            booking, self.payments.by_bookings([booking.id]).get(booking.id)
        )
        return AdminBookingDetails(
            # Câmpurile rezervării, ca valori (fără serializarea pentru JSON).
            **{name: getattr(out, name) for name in AdminBookingOut.model_fields},
            history=[AuditService.present(entry) for entry in history],
            user_quota=monthly_quota(self.db, booking.user, booking.start_time),
            uses_included_quota=uses_quota,
            quota_refunded=uses_quota and booking.status == BookingStatus.CANCELLED,
        )

    # ---------- anularea administrativă ----------
    def cancel(self, admin: User, booking_id: int, reason: str) -> AdminCancelResult:
        """Anulează rezervarea (activă și neîncheiată), cu motivul dat.

        Regula „cu cel puțin 2 ore înainte” nu se aplică administratorului.
        Plata încasată se rambursează integral; una neîncasată se anulează.
        """
        booking = self.bookings.get_for_update(booking_id)
        if booking is None:
            raise NotFoundError(f"Rezervarea {booking_id} nu există.")
        if booking.status != BookingStatus.CONFIRMED or booking.end_time <= now_local():
            raise ConflictError(
                "Rezervarea nu mai este activă (a fost deja anulată sau s-a încheiat).",
                code="BOOKING_NOT_ACTIVE",
            )

        code = BookingService.code(booking)
        refunded = uses_included_quota(booking.user)
        booking.status = BookingStatus.CANCELLED
        booking.cancelled_by = CancellationSource.ADMINISTRATOR
        booking.cancel_reason = reason
        refund = self.payment_service.refund_for_cancellation(
            booking, CancellationSource.ADMINISTRATOR, admin.id, reason
        )
        quota_note = " Cota folosită ți-a fost restituită." if refunded else ""
        if refund is not None:
            quota_note += f" Plata de {lei(refund.amount)} a fost rambursată integral."
        self.db.add(
            Notification(
                user_id=booking.user_id,
                category=NotificationCategory.CANCELLATION,
                title=f"Rezervarea {code} a fost anulată de administrator",
                body=(
                    f"{booking.facility.name}, {booking.start_time:%d.%m.%Y, %H:%M}–"
                    f"{booking.end_time:%H:%M}. Motiv: {reason.rstrip('.')}."
                    f"{quota_note} Poți alege alt interval din calendar."
                ),
                booking_id=booking.id,
            )
        )
        self.audit.booking_cancelled(booking, code, actor=admin)
        if refunded:
            self.audit.record(
                AuditEventType.QUOTA_REFUNDED,
                "Cotă restituită",
                actor_id=admin.id,
                description=f"{code} · anulată de administrator",
                result="Restituită",
                reference=code,
                target_user_id=booking.user_id,
                facility_id=booking.facility_id,
            )
        self.audit.record(
            AuditEventType.NOTIFICATION_SENT,
            "Anulare de către administrator",
            actor_id=None,
            description=f"{code} · notificare în aplicație",
            result="Trimisă",
            reference=code,
            target_user_id=booking.user_id,
            facility_id=booking.facility_id,
        )
        # Locul eliberat se oferă primului din lista de așteptare (ca la o anulare).
        notified = WaitlistOffers(self.db).offer_freed_slot(
            booking.facility_id, booking.start_time, booking.end_time
        )
        self.db.commit()
        self.db.refresh(booking)  # `updated_at` (momentul anulării) vine din DB
        payment = self.payments.by_bookings([booking.id]).get(booking.id)
        return AdminCancelResult(
            booking=self.present(booking, payment),
            quota_restored=refunded,
            waitlist_notified=notified,
            refund=PaymentService.present_refund(refund) if refund else None,
        )

    # ---------- exportul ----------
    def export_csv(self, tab: AdminBookingTab, filters: AdminBookingFilters) -> bytes:
        """Fila ca CSV pentru Excel (UTF-8 cu BOM, separator „;”, fără formule)."""
        header = [
            "Cod",
            "Persoană",
            "Rol",
            "Facilitate",
            "Început",
            "Sfârșit",
            "Status",
            "Anulată de",
            "Motiv anulare",
        ]
        rows = []
        for booking in self.bookings.list_admin_all(tab, filters, EXPORT_LIMIT):
            out = self.present(booking)
            rows.append(
                [
                    out.code,
                    out.user.name,
                    _ROLE_LABELS.get(out.user.role, out.user.role.value),
                    out.facility.name,
                    to_api(booking.start_time).isoformat(timespec="minutes"),
                    to_api(booking.end_time).isoformat(timespec="minutes"),
                    _STATUS_LABELS.get(out.status, out.status.value),
                    _CANCELLED_BY_LABELS.get(booking.cancelled_by, "")
                    if booking.cancelled_by
                    else "",
                    booking.cancel_reason or "",
                ]
            )
        return csv_bytes(header, rows)

    # ---------- lista de așteptare ----------
    def waitlist_page(
        self, filters: AdminWaitlistFilters, page: int, page_size: int
    ) -> tuple[list[WaitlistEntryOut], int]:
        entries, total = self.waitlist.list_admin(filters, page, page_size)
        presenter = WaitlistService(self.db)
        return [presenter.present(e) for e in entries], total
