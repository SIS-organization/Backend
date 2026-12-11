"""Acces la tabela `bookings` (doar interogări SQL, fără reguli de business)."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum

from sqlalchemy import Select, Time, and_, cast, exists, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.search import like_pattern, searchable
from app.models import Booking, BookingStatus, Payment, User
from app.models.enums import CancellationSource, PaymentStatus, PriceTier, UserRole


class BookingScope(str, Enum):
    """Ce rezervări să returneze lista."""

    UPCOMING = "upcoming"
    HISTORY = "history"
    ALL = "all"


class AdminBookingTab(str, Enum):
    """Filele paginii „Rezervări” a administratorului."""

    UPCOMING = "upcoming"  # active care nu s-au terminat
    HISTORY = "history"  # încheiate (nu și anulate)
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class AdminBookingFilters:
    """Filtrele din `GET /admin/bookings` (toate opționale, în afară de `now`)."""

    now: datetime
    q: str | None = None  # nume sau cod (ex. USV-0108-12)
    facility_id: int | None = None
    user_id: int | None = None
    date_from: date | None = None  # ziua începerii, ora locală
    date_to: date | None = None
    payment_status: PaymentStatus | None = None  # starea plății rezervării


def reduced_price_sql():
    """Rezervarea folosește una dintre cele 4 rezervări ale lunii la preț redus.
    Rezervările de dinainte de plăți (fără tarif) contează doar la studenți, ca
    vechea „cotă inclusă”. Interogarea trebuie să aibă `User` în join."""
    return or_(
        Booking.price_tier == PriceTier.REDUCED,
        and_(Booking.price_tier.is_(None), User.role == UserRole.STUDENT),
    )


def booking_code_sql():
    """Codul rezervării calculat în SQL, ca în `BookingService.code` (USV-MMDD-id)."""
    return func.concat(
        "USV-", func.to_char(Booking.start_time, "MMDD"), "-", Booking.id
    )


class BookingRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, booking: Booking) -> Booking:
        self.db.add(booking)
        self.db.flush()
        return booking

    def get(self, booking_id: int) -> Booking | None:
        return self.db.scalar(
            select(Booking)
            .options(joinedload(Booking.facility), joinedload(Booking.user))
            .where(Booking.id == booking_id)
        )

    def get_for_update(self, booking_id: int) -> Booking | None:
        """Rezervarea, blocată până la commit (două anulări simultane se așteaptă)."""
        return self.db.scalar(
            select(Booking)
            .options(joinedload(Booking.facility), joinedload(Booking.user))
            .where(Booking.id == booking_id)
            .with_for_update(of=Booking)
        )

    # ---------- lista administratorului (KAN-80) ----------
    def list_admin(
        self,
        tab: AdminBookingTab,
        filters: AdminBookingFilters,
        page: int,
        page_size: int,
    ) -> tuple[list[Booking], int]:
        """O pagină dintr-o filă. Returnează (elemente, total)."""
        query = self._admin_query(tab, filters)
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            self._admin_order(query, tab)
            .options(joinedload(Booking.facility), joinedload(Booking.user))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique()
        return list(items), total or 0

    def list_admin_all(
        self, tab: AdminBookingTab, filters: AdminBookingFilters, limit: int
    ) -> list[Booking]:
        """Toată fila (pentru export), cel mult `limit` rânduri."""
        query = self._admin_order(self._admin_query(tab, filters), tab)
        return list(
            self.db.scalars(
                query.options(
                    joinedload(Booking.facility), joinedload(Booking.user)
                ).limit(limit)
            ).unique()
        )

    def count_admin(self, tab: AdminBookingTab, filters: AdminBookingFilters) -> int:
        query = self._admin_query(tab, filters)
        return self.db.scalar(select(func.count()).select_from(query.subquery())) or 0

    @staticmethod
    def _admin_query(tab: AdminBookingTab, f: AdminBookingFilters) -> Select:
        running = (Booking.status == BookingStatus.CONFIRMED) & (
            Booking.end_time > f.now
        )
        query = select(Booking)
        if tab is AdminBookingTab.UPCOMING:
            query = query.where(running)
        elif tab is AdminBookingTab.HISTORY:
            query = query.where(Booking.status != BookingStatus.CANCELLED, ~running)
        else:
            query = query.where(Booking.status == BookingStatus.CANCELLED)

        if f.facility_id is not None:
            query = query.where(Booking.facility_id == f.facility_id)
        if f.user_id is not None:
            query = query.where(Booking.user_id == f.user_id)
        if f.date_from is not None:
            query = query.where(
                Booking.start_time >= datetime.combine(f.date_from, time.min)
            )
        if f.date_to is not None:
            next_day = datetime.combine(f.date_to + timedelta(days=1), time.min)
            query = query.where(Booking.start_time < next_day)
        if f.payment_status is not None:
            query = query.where(
                exists().where(
                    Payment.booking_id == Booking.id,
                    Payment.status == f.payment_status,
                )
            )
        if f.q:
            pattern = like_pattern(f.q)
            name = searchable(func.concat(User.first_name, " ", User.last_name))
            query = query.join(User, User.id == Booking.user_id).where(
                name.like(pattern, escape="\\")
                | searchable(booking_code_sql()).like(pattern, escape="\\")
            )
        return query

    @staticmethod
    def _admin_order(query: Select, tab: AdminBookingTab) -> Select:
        """Viitoare: cele mai apropiate întâi; istoric: cele mai recente întâi;
        anulate: cele mai recent anulate întâi (`updated_at` = momentul anulării)."""
        if tab is AdminBookingTab.UPCOMING:
            return query.order_by(Booking.start_time, Booking.id)
        if tab is AdminBookingTab.HISTORY:
            return query.order_by(Booking.start_time.desc(), Booking.id.desc())
        return query.order_by(Booking.updated_at.desc(), Booking.id.desc())

    def count_user_month(self, user_id: int, month_start: datetime) -> int:
        """Rezervările neanulate la preț redus ale utilizatorului care încep în
        luna dată (inclusiv cele în așteptarea plății)."""
        next_month = (month_start + timedelta(days=32)).replace(day=1)
        return (
            self.db.scalar(
                select(func.count())
                .select_from(Booking)
                .join(User, User.id == Booking.user_id)
                .where(
                    reduced_price_sql(),
                    Booking.user_id == user_id,
                    Booking.status != BookingStatus.CANCELLED,
                    Booking.start_time >= month_start,
                    Booking.start_time < next_month,
                )
            )
            or 0
        )

    def count_month_by_user(
        self, user_ids: list[int], month_start: datetime
    ) -> dict[int, int]:
        """Câte rezervări neanulate la preț redus are fiecare utilizator în luna
        dată (o singură interogare pentru o pagină întreagă de utilizatori)."""
        if not user_ids:
            return {}
        next_month = (month_start + timedelta(days=32)).replace(day=1)
        rows = self.db.execute(
            select(Booking.user_id, func.count())
            .join(User, User.id == Booking.user_id)
            .where(
                reduced_price_sql(),
                Booking.user_id.in_(user_ids),
                Booking.status != BookingStatus.CANCELLED,
                Booking.start_time >= month_start,
                Booking.start_time < next_month,
            )
            .group_by(Booking.user_id)
        ).all()
        return {user_id: n for user_id, n in rows}

    def list_for_user(
        self,
        user_id: int,
        scope: BookingScope,
        now: datetime,
        page: int,
        page_size: int,
        status: BookingStatus | None = None,
        facility_id: int | None = None,
    ) -> tuple[list[Booking], int]:
        """Rezervările unui utilizator, paginate. Returnează (elemente, total)."""
        is_upcoming = (Booking.status == BookingStatus.CONFIRMED) & (
            Booking.end_time > now
        )
        query = select(Booking).where(Booking.user_id == user_id)
        if scope is BookingScope.UPCOMING:
            query = query.where(is_upcoming).order_by(Booking.start_time)
        elif scope is BookingScope.HISTORY:
            query = query.where(~is_upcoming).order_by(Booking.start_time.desc())
        else:
            query = query.order_by(Booking.start_time.desc())

        if status is not None:
            query = query.where(Booking.status == status)
        if facility_id is not None:
            query = query.where(Booking.facility_id == facility_id)

        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            query.options(joinedload(Booking.facility), joinedload(Booking.user))
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique()
        return list(items), total or 0

    def list_active_overlapping(
        self, facility_id: int, start: datetime, end: datetime
    ) -> list[Booking]:
        """Rezervările active ale unei facilități care se suprapun cu [start, end).

        Titularul este încărcat odată cu rezervarea (fără o interogare pe rând).
        """
        return list(
            self.db.scalars(
                select(Booking)
                .options(joinedload(Booking.user))
                .where(
                    Booking.facility_id == facility_id,
                    Booking.status == BookingStatus.CONFIRMED,
                    Booking.start_time < end,
                    Booking.end_time > start,
                )
            )
        )

    def list_cancelled_overlapping(
        self,
        facility_id: int,
        start: datetime,
        end: datetime,
        source: CancellationSource,
    ) -> list[Booking]:
        """Rezervările anulate de `source` care se suprapun cu [start, end)."""
        return list(
            self.db.scalars(
                select(Booking)
                .where(
                    Booking.facility_id == facility_id,
                    Booking.status == BookingStatus.CANCELLED,
                    Booking.cancelled_by == source,
                    Booking.start_time < end,
                    Booking.end_time > start,
                )
                .order_by(Booking.start_time, Booking.id)
            )
        )

    # ---------- administrarea facilităților (KAN-82) ----------
    def count_active_from(self, facility_id: int, now: datetime) -> int:
        """Câte rezervări active ale facilității nu s-au terminat încă (viitoare
        sau în desfășurare)."""
        return (
            self.db.scalar(
                select(func.count()).where(
                    Booking.facility_id == facility_id,
                    Booking.status == BookingStatus.CONFIRMED,
                    Booking.end_time > now,
                )
            )
            or 0
        )

    def count_active_outside_hours(
        self, facility_id: int, now: datetime, opening: time, closing: time
    ) -> int:
        """Câte rezervări active neîncheiate ies din programul [opening, closing]."""
        return (
            self.db.scalar(
                select(func.count()).where(
                    Booking.facility_id == facility_id,
                    Booking.status == BookingStatus.CONFIRMED,
                    Booking.end_time > now,
                    or_(
                        cast(Booking.start_time, Time) < opening,
                        cast(Booking.end_time, Time) > closing,
                    ),
                )
            )
            or 0
        )

    def max_concurrent_from(self, facility_id: int, now: datetime) -> int:
        """Cele mai multe rezervări active neîncheiate din același interval (ex. 3
        culoare ocupate la 10:00 la bazin) – minimul pentru capacitate."""
        per_slot = (
            select(func.count().label("taken"))
            .where(
                Booking.facility_id == facility_id,
                Booking.status == BookingStatus.CONFIRMED,
                Booking.end_time > now,
            )
            .group_by(Booking.start_time)
            .subquery()
        )
        return self.db.scalar(select(func.max(per_slot.c.taken))) or 0

    def count_overlapping(
        self,
        facility_id: int,
        start: datetime,
        end: datetime,
        exclude_id: int | None = None,
    ) -> int:
        """Câte rezervări active se suprapun cu [start, end) la o facilitate."""
        query = select(func.count()).where(
            Booking.facility_id == facility_id,
            Booking.status == BookingStatus.CONFIRMED,
            Booking.start_time < end,
            Booking.end_time > start,
        )
        if exclude_id is not None:
            query = query.where(Booking.id != exclude_id)
        return self.db.scalar(query) or 0

    def user_has_overlapping(
        self,
        user_id: int,
        facility_id: int,
        start: datetime,
        end: datetime,
        exclude_id: int | None = None,
    ) -> bool:
        """Utilizatorul are deja o rezervare activă aici, în acel interval?"""
        query = select(func.count()).where(
            Booking.user_id == user_id,
            Booking.facility_id == facility_id,
            Booking.status == BookingStatus.CONFIRMED,
            Booking.start_time < end,
            Booking.end_time > start,
        )
        if exclude_id is not None:
            query = query.where(Booking.id != exclude_id)
        return (self.db.scalar(query) or 0) > 0

    # ---------- KAN-49: reminderele ----------
    def lock_reminders_due(
        self, now: datetime, lead: timedelta, limit: int
    ) -> list[Booking]:
        """Rezervările care încep în următoarele `lead` și n-au primit reminderul,
        blocate (`SKIP LOCKED`: două procese nu trimit același reminder).

        Sunt sărite: rezervările încă neplătite (plata poate expira), cele eliberate
        anticipat și cele făcute deja în fereastra reminderului (utilizatorul tocmai
        a primit confirmarea, cu aceleași detalii).
        """
        unpaid = exists().where(
            Payment.booking_id == Booking.id,
            Payment.status.in_((PaymentStatus.PENDING, PaymentStatus.FAILED)),
        )
        return list(
            self.db.scalars(
                select(Booking)
                .options(joinedload(Booking.facility), joinedload(Booking.user))
                .where(
                    Booking.status == BookingStatus.CONFIRMED,
                    Booking.reminder_sent_at.is_(None),
                    Booking.early_released_at.is_(None),
                    Booking.start_time > now,
                    Booking.start_time <= now + lead,
                    Booking.created_at <= Booking.start_time - lead,
                    ~unpaid,
                )
                .order_by(Booking.start_time, Booking.id)
                .limit(limit)
                .with_for_update(of=Booking, skip_locked=True)
            ).unique()
        )
