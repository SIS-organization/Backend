"""KAN-55: activitățile universității (cursuri și evenimente).

O activitate are **prioritate absolută**: fiecare apariție a ei este un rând în
`blocked_slots` (cu `activity_id`), deci intervalul nu mai poate fi rezervat
(`BookingService` refuză cu 409 SLOT_BLOCKED_BY_UNIVERSITY_ACTIVITY).

Reguli (aceleași ca în frontend):
- intervalul este în aceeași zi, la ore fixe, în programul bazei, și nu a început;
- repetarea săptămânală are o ultimă zi (cel mult 26 de săptămâni);
- nu se suprapune cu altă activitate sau cu o blocare de mentenanță
  (409 ACTIVITY_OVERLAPS_ACTIVITY);
- rezervările suprapuse cer confirmare (409 ACTIVITY_CONFLICTS_WITH_BOOKINGS);
  cu `resolveConflicts=true` sunt anulate, iar titularii primesc o notificare;
- o activitate începută își poate schimba doar detaliile și ora de sfârșit;
- anularea eliberează doar aparițiile viitoare.
Fiecare modificare se scrie în jurnal (KAN-59), în aceeași tranzacție.
Facilitatea este blocată (SELECT … FOR UPDATE) pe durata verificării, ca o
rezervare simultană să nu se strecoare între verificare și salvare.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.time import now_local, to_local_naive
from app.models import (
    ActivityStatus,
    ActivityType,
    AuditEventType,
    BlockedSlot,
    BlockReason,
    Booking,
    BookingStatus,
    Facility,
    Notification,
    NotificationCategory,
    RecurrenceFrequency,
    UniversityActivity,
    User,
)
from app.models.enums import CancellationSource
from app.repositories.activity_repository import ActivityFilters, ActivityRepository
from app.repositories.blocked_slot_repository import BlockedSlotRepository
from app.repositories.booking_repository import BookingRepository
from app.repositories.facility_repository import FacilityRepository
from app.schemas.activity import (
    ActivityCreate,
    ActivityOut,
    ActivityPreviewOut,
    Recurrence,
)
from app.schemas.payment import money
from app.services.audit_service import AuditService
from app.services.booking_service import BookingService
from app.services.payment_service import PaymentService, lei

# O serie săptămânală durează cel mult o jumătate de an (un semestru).
MAX_WEEKS = 26

_BLOCK_REASON = {
    ActivityType.COURSE: BlockReason.UNIVERSITY_COURSE,
    ActivityType.EVENT: BlockReason.UNIVERSITY_EVENT,
}


@dataclass(frozen=True)
class Plan:
    """Activitatea cerută, validată: ora locală și zilele aparițiilor."""

    start: datetime  # prima apariție
    end: datetime
    until: date | None
    dates: list[date]

    def interval(self, day: date) -> tuple[datetime, datetime]:
        """Intervalul aparițiilor dintr-o zi."""
        return (
            datetime.combine(day, self.start.time()),
            datetime.combine(day, self.end.time()),
        )


@dataclass
class Conflicts:
    """Ce s-ar suprapune cu aparițiile activității."""

    bookings: list[Booking]
    activities: list[UniversityActivity]
    other_blocks: list[BlockedSlot]  # mentenanță sau blocări vechi

    @property
    def blocked(self) -> bool:
        return bool(self.activities or self.other_blocks)


def describe_activity(activity: UniversityActivity, facility_name: str) -> str:
    """„Curs de baschet · Sală de sport · 08.01.2030, 10:00–12:00 · săptămânal…”."""
    text = (
        f"{activity.name} · {facility_name} · "
        f"{activity.start_time:%d.%m.%Y, %H:%M}–{activity.end_time:%H:%M}"
    )
    if activity.recurrence == RecurrenceFrequency.WEEKLY:
        text += f" · săptămânal până la {activity.recurrence_until:%d.%m.%Y}"
    return text


class ActivityService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.activities = ActivityRepository(db)
        self.blocked_slots = BlockedSlotRepository(db)
        self.bookings = BookingRepository(db)
        self.facilities = FacilityRepository(db)
        self.booking_rules = BookingService(db)
        self.audit = AuditService(db)
        # Rambursarea integrală a plăților rezervărilor anulate.
        self.payments = PaymentService(db)

    # ---------- citire ----------
    def get(self, activity_id: int) -> UniversityActivity:
        activity = self.activities.get(activity_id)
        if activity is None:
            raise NotFoundError(f"Activitatea {activity_id} nu există.")
        return activity

    def list_page(
        self, filters: ActivityFilters, page: int, page_size: int
    ) -> tuple[list[UniversityActivity], int]:
        return self.activities.list_page(filters, page, page_size)

    @staticmethod
    def present(activity: UniversityActivity) -> ActivityOut:
        return ActivityOut(
            id=activity.id,
            code=activity.code,
            name=activity.name,
            type=activity.type,
            facility_id=activity.facility_id,
            organizer=activity.organizer,
            start_time=activity.start_time,
            end_time=activity.end_time,
            recurrence=Recurrence(
                frequency=activity.recurrence, until=activity.recurrence_until
            ),
            calendar_message=activity.calendar_message,
            status=activity.status,
            created_by=activity.created_by_user_id,
            created_at=activity.created_at,
        )

    # ---------- previzualizare (nu modifică nimic) ----------
    def preview(
        self, body: ActivityCreate, activity_id: int | None = None
    ) -> ActivityPreviewOut:
        """Verifică intervalul. Cu `activity_id` (editare), activitatea respectivă nu
        se suprapune „cu ea însăși” și se aplică regulile de editare."""
        existing = self.get(activity_id) if activity_id is not None else None
        facility = self._facility(body.facility_id, lock=False)
        plan = self._plan(body, facility, existing=existing)
        conflicts = self._conflicts(
            facility.id, self._intervals(plan, plan.dates), activity_id
        )
        if conflicts.other_blocks:
            message = "Intervalul se suprapune cu o blocare de mentenanță."
        elif conflicts.activities:
            count = len(conflicts.activities)
            message = (
                "Intervalul se suprapune cu o altă activitate USV."
                if count == 1
                else f"Intervalul se suprapune cu {count} activități USV."
            )
        elif conflicts.bookings:
            count = len(conflicts.bookings)
            message = (
                "1 rezervare afectată" if count == 1 else f"{count} rezervări afectate"
            )
        else:
            message = "Interval disponibil · 0 rezervări afectate"
        to_refund, refund_total = self.payments.refundable(conflicts.bookings)
        return ActivityPreviewOut(
            payments_to_refund=to_refund,
            refund_total=money(refund_total),
            available=not conflicts.blocked and not conflicts.bookings,
            affected_bookings=[
                self.booking_rules.present(b) for b in conflicts.bookings
            ],
            overlapping_activities=[self.present(a) for a in conflicts.activities],
            message=message,
        )

    def check(self, body: ActivityCreate) -> tuple[Facility, Plan, Conflicts]:
        """Validează o activitate nouă și găsește suprapunerile, fără să modifice
        nimic (folosit de importul din CSV, KAN-106). Erorile de validare sunt
        aceleași ca la creare (`AppError`)."""
        facility = self._facility(body.facility_id, lock=False)
        plan = self._plan(body, facility)
        conflicts = self._conflicts(facility.id, self._intervals(plan, plan.dates))
        return facility, plan, conflicts

    # ---------- creare ----------
    def create(self, admin: User, body: ActivityCreate) -> UniversityActivity:
        activity = self.create_without_commit(admin, body)
        self.db.commit()
        return activity

    def create_without_commit(
        self, admin: User, body: ActivityCreate, note: str = ""
    ) -> UniversityActivity:
        """Toată crearea (reguli, apariții, rezervări anulate, jurnal), fără commit:
        importul din CSV (KAN-106) creează mai multe activități într-o singură
        tranzacție. `note` se adaugă la descrierea din jurnal."""
        facility = self._facility(body.facility_id, lock=True)
        plan = self._plan(body, facility)
        conflicts = self._conflicts(facility.id, self._intervals(plan, plan.dates))
        self._ensure_publishable(conflicts, body.resolve_conflicts)

        activity = self.activities.add(
            UniversityActivity(
                name=body.name,
                type=body.type,
                facility_id=facility.id,
                organizer=body.organizer,
                start_time=plan.start,
                end_time=plan.end,
                recurrence=body.recurrence.frequency,
                recurrence_until=plan.until,
                calendar_message=body.calendar_message or None,
                status=ActivityStatus.PUBLISHED,
                created_by_user_id=admin.id,
            )
        )
        for day in plan.dates:
            self._add_occurrence(activity, plan.interval(day), admin)
        cancelled = self._cancel_bookings(conflicts.bookings, activity, facility, admin)

        self.audit.record(
            AuditEventType.ACTIVITY_CREATED,
            "Activitate adăugată",
            actor_id=admin.id,
            description=describe_activity(activity, facility.name) + note,
            result=self._result("Publicată", cancelled),
            reference=activity.code,
            facility_id=facility.id,
            activity_id=activity.id,
        )
        return activity

    # ---------- editare ----------
    def update(
        self, admin: User, activity_id: int, body: ActivityCreate
    ) -> UniversityActivity:
        activity = self.activities.get_for_update(activity_id)
        if activity is None:
            raise NotFoundError(f"Activitatea {activity_id} nu există.")
        if activity.status == ActivityStatus.CANCELLED:
            raise ConflictError(
                "Activitatea a fost anulată și nu mai poate fi editată.",
                code="ACTIVITY_CANCELLED",
            )
        facility = self._facility(body.facility_id, lock=True)
        plan = self._plan(body, facility, existing=activity)
        now = now_local()
        slots = self.blocked_slots.list_for_activity(activity.id)

        if activity.start_time > now:
            # Încă neîncepută: aparițiile se refac după noua definiție. Zilele anulate
            # individual (`this_occurrence`) rămân anulate dacă sunt tot în serie.
            kept_days = {slot.start_time.date() for slot in slots}
            removed = set(self._days(activity.start_time, activity.recurrence_until))
            removed -= kept_days
            days = [day for day in plan.dates if day not in removed]
            new_intervals = self._intervals(plan, days)
            conflicts = self._conflicts(facility.id, new_intervals, activity.id)
            self._ensure_publishable(conflicts, body.resolve_conflicts)
            for slot in slots:
                self.blocked_slots.delete(slot)
            self._apply(activity, body, plan)
            for interval in new_intervals:
                self._add_occurrence(activity, interval, admin)
        else:
            # Începută: se schimbă doar detaliile și ora de sfârșit a aparițiilor
            # care nu s-au încheiat (`_plan` a verificat restul).
            live = [slot for slot in slots if slot.end_time > now]
            new_intervals = [
                (slot.start_time, datetime.combine(slot.start_time, plan.end.time()))
                for slot in live
            ]
            conflicts = self._conflicts(facility.id, new_intervals, activity.id)
            self._ensure_publishable(conflicts, body.resolve_conflicts)
            self._apply(activity, body, plan)
            for slot, (_, new_end) in zip(live, new_intervals, strict=True):
                slot.end_time = new_end
                slot.reason = _BLOCK_REASON[activity.type]
                slot.description = self._slot_description(activity)

        self.db.flush()
        cancelled = self._cancel_bookings(conflicts.bookings, activity, facility, admin)
        self.audit.record(
            AuditEventType.ACTIVITY_UPDATED,
            "Activitate modificată",
            actor_id=admin.id,
            description=describe_activity(activity, facility.name),
            result=self._result("Salvată", cancelled),
            reference=activity.code,
            facility_id=facility.id,
            activity_id=activity.id,
        )
        self.db.commit()
        return activity

    # ---------- anulare ----------
    def cancel(self, admin: User, activity_id: int, scope: str) -> int:
        """Eliberează aparițiile viitoare: doar următoarea (`this_occurrence`) sau
        toate (`this_and_following`, `series`). Returnează câte au fost eliberate.

        Aparițiile începute rămân (nu se eliberează un interval în desfășurare).
        Fără apariții viitoare rămase, activitatea devine `cancelled`.
        """
        activity = self.activities.get_for_update(activity_id)
        if activity is None:
            raise NotFoundError(f"Activitatea {activity_id} nu există.")
        if activity.status == ActivityStatus.CANCELLED:
            raise ConflictError(
                "Activitatea este deja anulată.", code="ACTIVITY_CANCELLED"
            )
        now = now_local()
        future = [
            slot
            for slot in self.blocked_slots.list_for_activity(activity.id)
            if slot.start_time > now
        ]
        if not future:
            raise ConflictError(
                "Activitatea nu mai are intervale viitoare de eliberat.",
                code="ACTIVITY_ALREADY_ENDED",
            )
        released = future[:1] if scope == "this_occurrence" else future
        for slot in released:
            self.blocked_slots.delete(slot)
        whole = len(released) == len(future)
        if whole:
            activity.status = ActivityStatus.CANCELLED
            activity.cancelled_at = now

        facility = self.facilities.get(activity.facility_id)
        days = ", ".join(f"{slot.start_time:%d.%m.%Y}" for slot in released)
        self.audit.record(
            AuditEventType.ACTIVITY_CANCELLED,
            "Activitate anulată" if whole else "Apariție anulată",
            actor_id=admin.id,
            description=(
                f"{describe_activity(activity, facility.name)} · eliberat: {days}"
            ),
            result=(
                "1 interval eliberat"
                if len(released) == 1
                else f"{len(released)} intervale eliberate"
            ),
            reference=activity.code,
            facility_id=activity.facility_id,
            activity_id=activity.id,
        )
        self.db.commit()
        return len(released)

    # ---------- reguli ----------
    def _facility(self, facility_id: int, lock: bool) -> Facility:
        facility = (
            self.facilities.get_for_update(facility_id)
            if lock
            else self.facilities.get(facility_id)
        )
        if facility is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        return facility

    def _plan(
        self,
        body: ActivityCreate,
        facility: Facility,
        existing: UniversityActivity | None = None,
    ) -> Plan:
        """Validează intervalul (în programul facilității) și repetarea; întoarce
        zilele aparițiilor."""
        start, end = to_local_naive(body.start_time), to_local_naive(body.end_time)
        on_the_hour = all(
            (t.minute, t.second, t.microsecond) == (0, 0, 0) for t in (start, end)
        )
        if (
            not on_the_hour
            or start.date() != end.date()
            or end <= start
            or start.time() < facility.opening_time
            or end.time() > facility.closing_time
        ):
            raise UnprocessableError(
                "Intervalul trebuie să fie în aceeași zi, la ore fixe, între "
                f"{facility.opening_time:%H:%M} și {facility.closing_time:%H:%M}.",
                code="INVALID_TIME_RANGE",
            )

        weekly = body.recurrence.frequency == RecurrenceFrequency.WEEKLY
        until = body.recurrence.until if weekly else None
        if weekly and (until is None or until < start.date()):
            raise UnprocessableError(
                "Pentru repetare alege data ultimei apariții (după prima zi).",
                code="INVALID_RECURRENCE",
            )
        if weekly and until > start.date() + timedelta(weeks=MAX_WEEKS):
            raise UnprocessableError(
                f"Repetarea poate dura cel mult {MAX_WEEKS} de săptămâni.",
                code="INVALID_RECURRENCE",
            )

        now = now_local()
        if existing is not None and existing.start_time <= now:
            # Activitate începută: facilitatea, prima apariție și repetarea rămân.
            same = (
                body.facility_id == existing.facility_id
                and start == existing.start_time
                and body.recurrence.frequency == existing.recurrence
                and until == existing.recurrence_until
            )
            if not same:
                raise UnprocessableError(
                    "Activitatea a început deja: facilitatea, ziua, ora de început "
                    "și repetarea nu se mai pot schimba.",
                    code="ACTIVITY_ALREADY_STARTED",
                )
        elif start <= now:
            raise UnprocessableError(
                "Intervalul a început deja. Alege o oră viitoare.",
                code="INVALID_TIME_RANGE",
            )

        days = self._days(start, until)
        if datetime.combine(days[-1], end.time()) <= now:
            raise UnprocessableError(
                "Ora de sfârșit a trecut deja.", code="INVALID_TIME_RANGE"
            )
        return Plan(start=start, end=end, until=until, dates=days)

    @staticmethod
    def _days(start: datetime, until: date | None) -> list[date]:
        """Ziua primei apariții și, săptămânal, următoarele până la `until`."""
        days = [start.date()]
        while until is not None and days[-1] + timedelta(weeks=1) <= until:
            days.append(days[-1] + timedelta(weeks=1))
        return days

    @staticmethod
    def _intervals(plan: Plan, days: list[date]) -> list[tuple[datetime, datetime]]:
        return [plan.interval(day) for day in days]

    def _conflicts(
        self,
        facility_id: int,
        intervals: list[tuple[datetime, datetime]],
        ignore_activity_id: int | None = None,
    ) -> Conflicts:
        """Rezervările active, activitățile și blocările suprapuse (fără duplicate).

        Contează doar ce nu s-a terminat încă: o rezervare trecută nu se anulează.
        """
        now = now_local()
        conflicts = Conflicts(bookings=[], activities=[], other_blocks=[])
        seen_bookings: set[int] = set()
        seen_activities: set[int] = set()
        for start, end in intervals:
            if end <= now:
                continue
            for slot in self.blocked_slots.list_overlapping(facility_id, start, end):
                if slot.activity_id is None:
                    conflicts.other_blocks.append(slot)
                elif (
                    slot.activity_id != ignore_activity_id
                    and slot.activity_id not in seen_activities
                ):
                    seen_activities.add(slot.activity_id)
                    conflicts.activities.append(self.activities.get(slot.activity_id))
            for booking in self.bookings.list_active_overlapping(
                facility_id, max(start, now), end
            ):
                if booking.id not in seen_bookings:
                    seen_bookings.add(booking.id)
                    conflicts.bookings.append(booking)
        conflicts.bookings.sort(key=lambda b: (b.start_time, b.id))
        return conflicts

    @staticmethod
    def _ensure_publishable(conflicts: Conflicts, resolve: bool) -> None:
        if conflicts.blocked:
            raise ConflictError(
                "Intervalul se suprapune cu o altă activitate sau cu o blocare "
                "de mentenanță.",
                code="ACTIVITY_OVERLAPS_ACTIVITY",
            )
        if conflicts.bookings and not resolve:
            count = len(conflicts.bookings)
            raise ConflictError(
                f"Intervalul are {count} rezervări suprapuse. Revizuiește-le "
                "(previzualizare), apoi retrimite cu resolveConflicts=true.",
                code="ACTIVITY_CONFLICTS_WITH_BOOKINGS",
                extensions={"affectedBookings": count},
            )

    @staticmethod
    def _apply(activity: UniversityActivity, body: ActivityCreate, plan: Plan) -> None:
        activity.name = body.name
        activity.type = body.type
        activity.facility_id = body.facility_id
        activity.organizer = body.organizer
        activity.start_time = plan.start
        activity.end_time = plan.end
        activity.recurrence = body.recurrence.frequency
        activity.recurrence_until = plan.until
        activity.calendar_message = body.calendar_message or None

    @staticmethod
    def _slot_description(activity: UniversityActivity) -> str:
        """Textul blocării din calendar: mesajul activității sau numele ei."""
        return activity.calendar_message or activity.name

    def _add_occurrence(
        self,
        activity: UniversityActivity,
        interval: tuple[datetime, datetime],
        admin: User,
    ) -> None:
        start, end = interval
        self.blocked_slots.add(
            BlockedSlot(
                facility_id=activity.facility_id,
                created_by_user_id=admin.id,
                start_time=start,
                end_time=end,
                reason=_BLOCK_REASON[activity.type],
                description=self._slot_description(activity),
                activity_id=activity.id,
            )
        )

    def _cancel_bookings(
        self,
        bookings: list[Booking],
        activity: UniversityActivity,
        facility: Facility,
        admin: User,
    ) -> int:
        """Anulează rezervările suprapuse, cu notificare și jurnal pentru fiecare."""
        for booking in bookings:
            code = self.booking_rules.code(booking)
            booking.status = BookingStatus.CANCELLED
            booking.cancelled_by = CancellationSource.UNIVERSITY_ACTIVITY
            booking.cancel_reason = f"Interval rezervat pentru „{activity.name}”."
            refund = self.payments.refund_for_cancellation(
                booking,
                CancellationSource.UNIVERSITY_ACTIVITY,
                admin.id,
                booking.cancel_reason,
            )
            refund_note = (
                f" Plata de {lei(refund.amount)} a fost rambursată integral."
                if refund is not None
                else ""
            )
            self.db.add(
                Notification(
                    user_id=booking.user_id,
                    category=NotificationCategory.UNIVERSITY_ACTIVITY,
                    title=f"Rezervarea {code} a fost anulată",
                    body=(
                        f"{facility.name}, {booking.start_time:%d.%m.%Y, %H:%M}–"
                        f"{booking.end_time:%H:%M}: intervalul a fost rezervat "
                        f"pentru „{activity.name}” ({activity.organizer}), care are "
                        f"prioritate.{refund_note} Poți alege alt interval din "
                        "calendar."
                    ),
                    booking_id=booking.id,
                )
            )
            self.audit.booking_cancelled(booking, code, actor=admin)
            self.audit.record(
                AuditEventType.NOTIFICATION_SENT,
                "Anulare din cauza unei activități USV",
                actor_id=None,
                description=f"{code} · notificare în aplicație",
                result="Trimisă",
                reference=code,
                target_user_id=booking.user_id,
                facility_id=facility.id,
                activity_id=activity.id,
            )
        self.db.flush()
        return len(bookings)

    @staticmethod
    def _result(action: str, cancelled: int) -> str:
        if cancelled == 0:
            return action
        noun = "rezervare anulată" if cancelled == 1 else "rezervări anulate"
        return f"{action} · {cancelled} {noun}"
