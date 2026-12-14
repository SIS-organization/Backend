"""Regulile de business pentru rezervări (cerința 3.6).

Plata: la creare se fixează tariful (preț redus pentru primele 4 rezervări ale
lunii ale studenților și cadrelor didactice, altfel preț întreg) și prețul. Un preț
mai mare de 0 lei creează o plată `pending`: rezervarea ține intervalul 15 minute
și apare în API ca `pending_payment` (în baza de date rămâne `confirmed`, deci
ocupă locul ca orice rezervare activă). Neplătită la timp, se anulează automat
(`PaymentFlowService.expire_due`). Anularea de către titular rambursează integral
o plată încasată; o rezervare neplătită se poate anula oricând.
"""

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnprocessableError,
)
from app.core.time import now_local, to_local_naive
from app.models import (
    AuditEventType,
    Booking,
    BookingStatus,
    Facility,
    Notification,
    NotificationCategory,
    Payment,
    PaymentStatus,
    User,
    UserRole,
)
from app.models.enums import BlockReason, CancellationSource
from app.repositories.blocked_slot_repository import BlockedSlotRepository
from app.repositories.booking_repository import BookingRepository, BookingScope
from app.repositories.facility_repository import FacilityRepository
from app.repositories.payment_repository import OPEN_STATUSES, PaymentRepository
from app.repositories.user_repository import UserRepository
from app.schemas.booking import BookingOut, BookingUser
from app.schemas.facility import FacilitySummary
from app.schemas.payment import PaymentSummaryOut, money
from app.services.audit_service import AuditService
from app.services.booking_notices import BookingNotices
from app.services.pricing_service import quote
from app.services.waitlist_offers import WaitlistOffers

# „Plata încă necunoscută”: `present` o caută singur în baza de date.
_LOOKUP = object()

# Motivele pentru care o facilitate nu poate fi folosită (nu e o activitate USV).
_MAINTENANCE_REASONS = {
    BlockReason.MAINTENANCE,
    BlockReason.REPAIR,
    BlockReason.CLEANING,
}


class BookingService:
    """Creare, citire, mutare și anulare de rezervări."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.bookings = BookingRepository(db)
        self.facilities = FacilityRepository(db)
        self.blocked_slots = BlockedSlotRepository(db)
        self.payments = PaymentRepository(db)
        self.users = UserRepository(db)
        self.audit = AuditService(db)
        self.settings = get_settings()

    @staticmethod
    def code(booking: Booking) -> str:
        """Codul afișat în interfață și în jurnal (ex. „USV-0108-12”)."""
        return f"USV-{booking.start_time:%m%d}-{booking.id}"

    # ---------- CREATE ----------
    def create(
        self,
        user: User,
        facility_id: int,
        start_time: datetime,
        end_time: datetime,
        expected_price: Decimal | None = None,
    ) -> Booking:
        """Creează rezervarea cu prețul ei; prețul > 0 lei → plată `pending`.

        `expected_price` (prețul afișat utilizatorului) diferit de cel calculat
        acum → 409 PRICE_CHANGED, fără să se creeze nimic.
        """
        start, end = to_local_naive(start_time), to_local_naive(end_time)
        self._validate_slot(start, end)
        facility = self._ensure_slot_available(user.id, facility_id, start, end)

        booking = Booking(
            user_id=user.id, facility_id=facility_id, start_time=start, end_time=end
        )
        payment = self.price_new_booking(user, booking, facility, expected_price)
        # KAN-59: în aceeași tranzacție cu rezervarea.
        note = (
            f"în așteptarea plății ({self.settings.payment_timeout_minutes} minute)"
            if payment
            else None
        )
        self.audit.booking_confirmed(booking, self.code(booking), actor=user, note=note)
        if payment is None:
            # KAN-49: confirmarea pe e-mail; o rezervare cu preț o primește la plată
            # (e-mailul cu chitanța), nu acum, cât timp nu e încă plătită.
            BookingNotices(self.db).confirmed(booking)
        self.db.commit()
        return self._reload(booking.id)

    def price_new_booking(
        self,
        user: User,
        booking: Booking,
        facility: Facility,
        expected_price: Decimal | None = None,
    ) -> Payment | None:
        """Fixează tariful și prețul unei rezervări noi, o salvează și, dacă prețul
        este mai mare de 0 lei, creează plata `pending` (fără commit).

        Utilizatorul este blocat până la commit: două rezervări simultane ale
        aceleiași persoane nu pot lua amândouă ultima rezervare la preț redus.
        """
        self.users.get_for_update(user.id)
        price = quote(self.db, user, facility, booking.start_time)
        if expected_price is not None and Decimal(expected_price) != price.amount:
            raise ConflictError(
                "Prețul s-a schimbat de la afișare. Verifică noul preț și confirmă "
                "din nou.",
                code="PRICE_CHANGED",
                extensions={
                    "expectedPrice": float(expected_price),
                    "currentPrice": float(price.amount),
                    "priceTier": price.tier.value,
                },
            )
        booking.price_tier = price.tier
        booking.price = price.amount
        self.bookings.add(booking)
        if price.amount <= 0:
            return None
        return self.payments.add(
            Payment(
                booking_id=booking.id,
                user_id=user.id,
                amount=price.amount,
                price_tier=price.tier,
                status=PaymentStatus.PENDING,
                attempts=0,
                expires_at=now_local()
                + timedelta(minutes=self.settings.payment_timeout_minutes),
            )
        )

    # ---------- READ ----------
    def get(self, user: User, booking_id: int) -> Booking:
        booking = self.bookings.get(booking_id)
        if booking is None:
            raise NotFoundError(f"Rezervarea {booking_id} nu există.")
        self._ensure_can_access(user, booking)
        return booking

    def list_for_user(
        self,
        user: User,
        scope: BookingScope,
        page: int,
        page_size: int,
        status: BookingStatus | None = None,
        facility_id: int | None = None,
    ) -> tuple[list[Booking], int]:
        return self.bookings.list_for_user(
            user.id, scope, now_local(), page, page_size, status, facility_id
        )

    def present(self, booking: Booking, payment=_LOOKUP) -> BookingOut:
        """Rezervarea în forma din API (cu câmpurile calculate din Swagger).

        `payment`: plata rezervării, dacă a fost deja citită (listele o citesc pe
        toate odată); altfel este căutată aici.
        """
        if payment is _LOOKUP:
            payment = self.payments.by_bookings([booking.id]).get(booking.id)
        active = booking.status == BookingStatus.CONFIRMED
        unpaid = active and payment is not None and payment.status in OPEN_STATUSES
        cancellable_until = (
            booking.start_time - timedelta(hours=self.settings.min_cancel_notice_hours)
            if active
            else None
        )
        return BookingOut(
            id=booking.id,
            code=self.code(booking),
            facility=FacilitySummary(
                id=booking.facility.id,
                name=booking.facility.name,
                campus=booking.facility.location,
            ),
            user=BookingUser(
                id=booking.user.id,
                name=f"{booking.user.first_name} {booking.user.last_name}",
                role=booking.user.role,
            ),
            start_time=booking.start_time,
            end_time=booking.end_time,
            duration_minutes=int(
                (booking.end_time - booking.start_time).total_seconds() // 60
            ),
            status="pending_payment" if unpaid else booking.status,
            price_tier=booking.price_tier,
            price=money(booking.price) if booking.price is not None else None,
            payment=_summary(payment),
            payment_due_at=payment.expires_at if unpaid else None,
            # Rezervarea anulată nu mai poate fi modificată, deci `updated_at`
            # este chiar momentul anulării.
            cancelled_at=(
                booking.updated_at
                if booking.status == BookingStatus.CANCELLED
                else None
            ),
            cancelled_by=booking.cancelled_by,
            cancel_reason=booking.cancel_reason,
            cancellable_until=cancellable_until,
            # O rezervare neplătită se poate anula oricând (nu s-a plătit nimic).
            can_cancel=unpaid
            or (cancellable_until is not None and now_local() <= cancellable_until),
            can_release_early=active
            and not unpaid
            and booking.early_released_at is None
            and booking.start_time <= now_local() < booking.end_time,
            early_released_at=booking.early_released_at,
            replaced_booking_id=booking.replaced_booking_id,
            created_at=booking.created_at,
            updated_at=booking.updated_at,
        )

    # ---------- UPDATE (mutare în alt interval) ----------
    def reschedule(
        self,
        user: User,
        booking_id: int,
        start_time: datetime,
        end_time: datetime,
    ) -> Booking:
        booking = self.get(user, booking_id)
        self._ensure_active(booking, code="INVALID_BOOKING_STATE")
        self._ensure_notice(
            booking,
            code="MODIFICATION_WINDOW_EXPIRED",
            action="modificată",
        )

        start, end = to_local_naive(start_time), to_local_naive(end_time)
        self._validate_slot(start, end)
        self._ensure_slot_available(
            booking.user_id, booking.facility_id, start, end, exclude_id=booking.id
        )

        old_start, old_end = booking.start_time, booking.end_time
        booking.start_time = start
        booking.end_time = end
        if (old_start, old_end) != (start, end):
            # KAN-49: noul interval primește reminderul lui.
            booking.reminder_sent_at = None
            # Intervalul vechi s-a eliberat: îl primește lista de așteptare.
            WaitlistOffers(self.db).offer_freed_slot(
                booking.facility_id, old_start, old_end
            )
        self.db.commit()
        return self._reload(booking.id)

    # ---------- DELETE (anulare = "soft delete") ----------
    def cancel(
        self, user: User, booking_id: int, reason: str | None = None
    ) -> tuple[Booking, int]:
        """Anulează rezervarea, rambursează integral plata încasată și oferă locul
        listei de așteptare (KAN-45). O rezervare încă neplătită se poate anula
        oricând (plata ei se anulează, fără rambursare).

        Returnează rezervarea, câți utilizatori au primit oferta și rambursarea.
        """
        booking = self.get(user, booking_id)
        self._ensure_active(booking, code="BOOKING_NOT_CANCELLABLE_IN_STATE")
        payment = self.payments.get_by_booking_for_update(booking.id)
        unpaid = payment is not None and payment.status in OPEN_STATUSES
        if not unpaid:
            self._ensure_notice(
                booking,
                code="CANCELLATION_WINDOW_EXPIRED",
                action="anulată",
            )

        booking.status = BookingStatus.CANCELLED
        # Un administrator care anulează rezervarea altcuiva apare ca atare.
        by_admin = user.role == UserRole.ADMINISTRATOR and booking.user_id != user.id
        booking.cancelled_by = (
            CancellationSource.ADMINISTRATOR if by_admin else CancellationSource.USER
        )
        booking.cancel_reason = (reason or "").strip() or None
        # KAN-59: autorul este cel care anulează (titularul sau administratorul).
        self.audit.booking_cancelled(booking, self.code(booking), actor=user)
        # Import local: PaymentService folosește BookingService (codul rezervării).
        from app.services.payment_service import PaymentService

        refund = PaymentService(self.db).refund_for_cancellation(
            booking,
            booking.cancelled_by,
            user.id,
            booking.cancel_reason or "Anulare cu cel puțin 2 ore înainte.",
        )
        # KAN-49: anunțul anulării, în aplicație și pe e-mail, către titular.
        BookingNotices(self.db).cancelled(
            booking, refund, by_admin=by_admin, unpaid=unpaid
        )
        notified = WaitlistOffers(self.db).offer_freed_slot(
            booking.facility_id, booking.start_time, booking.end_time
        )
        self.db.commit()
        return self._reload(booking.id), notified, refund

    # ---------- KAN-40: eliberarea anticipată ----------
    def release_early(
        self, user: User, booking_id: int, release_from: datetime
    ) -> tuple[Booking, int]:
        """„Pleci la 18:30? Anunță eliberarea anticipată.”

        Doar pentru o rezervare activă, plătită, în desfășurare și neeliberată încă;
        `release_from` este între acum și sfârșitul rezervării (rotunjit la minut).
        Rezervarea nu se anulează și nu se rambursează: rămâne în istoric și devine
        „finalizată” la sfârșitul intervalului, cu `earlyReleasedAt`. Titularii
        rezervărilor de la aceeași facilitate care încep imediat după primesc
        vestea că pot începe mai devreme (nu se creează nicio rezervare peste cea
        existentă). Întoarce rezervarea și câte persoane au fost anunțate.
        """
        booking = self.bookings.get_for_update(booking_id)
        if booking is None:
            raise NotFoundError(f"Rezervarea {booking_id} nu există.")
        self._ensure_can_access(user, booking)
        self._ensure_active(booking, code="BOOKING_NOT_ACTIVE")
        if booking.early_released_at is not None:
            raise ConflictError(
                "Rezervarea a fost deja eliberată anticipat.",
                code="BOOKING_ALREADY_RELEASED",
            )
        payment = self.payments.get_by_booking_for_update(booking.id)
        if payment is not None and payment.status in OPEN_STATUSES:
            raise ConflictError(
                "Rezervarea nu este plătită, deci nu este în desfășurare.",
                code="BOOKING_NOT_PAID",
            )
        now = now_local()
        if not booking.start_time <= now < booking.end_time:
            raise UnprocessableError(
                "Eliberarea anticipată este posibilă doar în timpul rezervării.",
                code="BOOKING_NOT_IN_PROGRESS",
            )
        moment = to_local_naive(release_from).replace(second=0, microsecond=0)
        earliest = now.replace(second=0, microsecond=0)
        if not (max(earliest, booking.start_time) <= moment < booking.end_time):
            raise UnprocessableError(
                f"Ora eliberării trebuie să fie între {earliest:%H:%M} și "
                f"{booking.end_time:%H:%M}.",
                code="INVALID_TIME_RANGE",
            )

        booking.early_released_at = moment
        code = self.code(booking)
        minutes = int((booking.end_time - moment).total_seconds() // 60)
        notified = self._announce_early_start(booking, moment)
        self.audit.record(
            AuditEventType.BOOKING_RELEASED_EARLY,
            "Eliberare anticipată",
            actor_id=user.id,
            description=(
                f"{booking.facility.name} · liber de la {moment:%H:%M} până la "
                f"{booking.end_time:%H:%M} ({minutes} min)"
            ),
            result=(
                "1 persoană anunțată"
                if notified == 1
                else f"{notified} persoane anunțate"
            ),
            reference=code,
            target_user_id=booking.user_id,
            facility_id=booking.facility_id,
        )
        self.db.commit()
        return self._reload(booking.id), notified

    def _announce_early_start(self, booking: Booking, moment: datetime) -> int:
        """Anunță titularii rezervărilor de la aceeași facilitate care încep la
        sfârșitul acesteia că pot începe de la `moment` (fără commit). Întoarce
        câte persoane au fost anunțate (o persoană are cel mult o rezervare într-un
        interval la aceeași facilitate)."""
        following = [
            b
            for b in self.bookings.list_active_overlapping(
                booking.facility_id,
                booking.end_time,
                booking.end_time + timedelta(minutes=1),
            )
            if b.start_time == booking.end_time and b.user_id != booking.user_id
        ]
        for b in following:
            self.db.add(
                Notification(
                    user_id=b.user_id,
                    category=NotificationCategory.REMINDER,
                    title="Poți începe antrenamentul mai devreme.",
                    body=(
                        f"{booking.facility.name} s-a eliberat de la "
                        f"{moment:%H:%M}. Rezervarea ta {self.code(b)} începe la "
                        f"{b.start_time:%H:%M}; poți veni mai devreme."
                    ),
                    booking_id=b.id,
                )
            )
        return len(following)

    # ---------- reguli ----------
    def _validate_slot(self, start: datetime, end: datetime) -> None:
        """Verificări care nu au nevoie de baza de date."""
        s = self.settings
        if end <= start:
            raise UnprocessableError(
                "Ora de sfârșit trebuie să fie după ora de început.",
                code="INVALID_TIME_RANGE",
            )
        duration = int((end - start).total_seconds() // 60)
        if duration != s.slot_minutes:
            raise UnprocessableError(
                f"O rezervare durează exact {s.slot_minutes} de minute.",
                code="INVALID_TIME_RANGE",
            )
        if start.minute != 0 or start.second != 0 or start.microsecond != 0:
            raise UnprocessableError(
                "Rezervarea trebuie să înceapă la o oră fixă (ex. 10:00).",
                code="INVALID_TIME_RANGE",
            )
        # Programul este al fiecărei facilități (KAN-82): se verifică în
        # `_ensure_slot_available`, după ce facilitatea este citită.
        if start.date() != end.date():
            raise UnprocessableError(
                "Rezervarea trebuie să înceapă și să se termine în aceeași zi.",
                code="OUTSIDE_OPENING_HOURS",
            )
        if start < now_local():
            raise UnprocessableError(
                "Nu se pot face rezervări în trecut.", code="SLOT_IN_THE_PAST"
            )

    def _ensure_slot_available(
        self,
        user_id: int,
        facility_id: int,
        start: datetime,
        end: datetime,
        exclude_id: int | None = None,
    ) -> Facility:
        """Verificări pe baza de date; blochează facilitatea până la commit.
        Întoarce facilitatea (pentru preț)."""
        facility = self.facilities.get_for_update(facility_id)
        if facility is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        if start.time() < facility.opening_time or end.time() > facility.closing_time:
            raise UnprocessableError(
                f"Programul pentru {facility.name} este "
                f"{facility.opening_time:%H:%M}–{facility.closing_time:%H:%M}.",
                code="OUTSIDE_OPENING_HOURS",
            )
        if not facility.is_active:
            raise ConflictError(
                f"{facility.name} nu este disponibilă momentan.",
                code="FACILITY_UNDER_MAINTENANCE",
            )

        blocked = self.blocked_slots.find_overlapping(facility_id, start, end)
        if blocked is not None:
            if blocked.reason in _MAINTENANCE_REASONS:
                raise ConflictError(
                    f"{facility.name} este în mentenanță în acest interval.",
                    code="FACILITY_UNDER_MAINTENANCE",
                )
            raise ConflictError(
                "Intervalul este ocupat de o activitate a universității.",
                code="SLOT_BLOCKED_BY_UNIVERSITY_ACTIVITY",
            )

        if self.bookings.user_has_overlapping(
            user_id, facility_id, start, end, exclude_id
        ):
            raise ConflictError(
                "Ai deja o rezervare la această facilitate în acest interval.",
                code="USER_ALREADY_BOOKED",
            )

        taken = self.bookings.count_overlapping(facility_id, start, end, exclude_id)
        if taken >= facility.capacity:
            raise ConflictError(
                "Intervalul este deja rezervat.",
                code="SLOT_ALREADY_BOOKED",
                # Intervalul este ocupat de rezervări: se poate intra pe lista
                # de așteptare (POST /waitlist).
                extensions={"waitlistAvailable": True},
            )
        return facility

    def _ensure_can_access(self, user: User, booking: Booking) -> None:
        if booking.user_id != user.id and user.role != UserRole.ADMINISTRATOR:
            raise ForbiddenError("Nu ai acces la această rezervare.")

    def _ensure_active(self, booking: Booking, code: str) -> None:
        if booking.status != BookingStatus.CONFIRMED:
            raise ConflictError("Rezervarea nu mai este activă.", code=code)

    def _ensure_notice(self, booking: Booking, code: str, action: str) -> None:
        """Rezervarea poate fi schimbată doar cu cel puțin N ore înainte."""
        hours = self.settings.min_cancel_notice_hours
        if booking.start_time - now_local() < timedelta(hours=hours):
            raise UnprocessableError(
                f"Rezervarea poate fi {action} cu cel puțin {hours} ore înainte.",
                code=code,
            )

    def _reload(self, booking_id: int) -> Booking:
        """Reîncarcă rezervarea cu facilitatea și utilizatorul (pentru răspuns)."""
        self.db.expire_all()
        booking = self.bookings.get(booking_id)
        assert booking is not None
        return booking


def _summary(payment: Payment | None) -> PaymentSummaryOut | None:
    """Plata, pe scurt (Swagger: PaymentSummary)."""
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
