"""Acces la tabela `waitlist_entries` (doar interogări SQL, fără reguli de business)."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.search import like_pattern, searchable
from app.models import AccessStatus, User, WaitlistEntry, WaitlistStatus

# Intrările care încă așteaptă (sunt „pe listă").
OPEN_STATUSES = (WaitlistStatus.ACTIVE, WaitlistStatus.OFFERED)


@dataclass(frozen=True)
class AdminWaitlistFilters:
    """Filtrele din `GET /admin/waitlist` (toate opționale)."""

    q: str | None = None  # numele persoanei
    facility_id: int | None = None
    user_id: int | None = None
    date_from: date | None = None  # ziua intervalului așteptat, ora locală
    date_to: date | None = None


class WaitlistRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, entry: WaitlistEntry) -> WaitlistEntry:
        self.db.add(entry)
        self.db.flush()
        return entry

    def get(self, entry_id: int) -> WaitlistEntry | None:
        return self.db.scalar(
            select(WaitlistEntry)
            .options(joinedload(WaitlistEntry.facility), joinedload(WaitlistEntry.user))
            .where(WaitlistEntry.id == entry_id)
        )

    def list_for_user(
        self, user_id: int, status: WaitlistStatus | None = None
    ) -> list[WaitlistEntry]:
        query = (
            select(WaitlistEntry)
            .options(joinedload(WaitlistEntry.facility), joinedload(WaitlistEntry.user))
            .where(WaitlistEntry.user_id == user_id)
            .order_by(WaitlistEntry.start_time, WaitlistEntry.id)
        )
        if status is not None:
            query = query.where(WaitlistEntry.status == status)
        return list(self.db.scalars(query))

    def find_open(
        self, user_id: int, facility_id: int, start: datetime
    ) -> WaitlistEntry | None:
        """Intrarea încă deschisă a utilizatorului pe acest interval (dacă există)."""
        return self.db.scalars(
            select(WaitlistEntry).where(
                WaitlistEntry.user_id == user_id,
                WaitlistEntry.facility_id == facility_id,
                WaitlistEntry.start_time == start,
                WaitlistEntry.status.in_(OPEN_STATUSES),
            )
        ).first()

    def position(self, entry: WaitlistEntry) -> int:
        """Locul în listă (1 = primul), după ordinea înscrierii."""
        ahead = self.db.scalar(
            select(func.count()).where(
                WaitlistEntry.facility_id == entry.facility_id,
                WaitlistEntry.start_time == entry.start_time,
                WaitlistEntry.status.in_(OPEN_STATUSES),
                WaitlistEntry.id < entry.id,
            )
        )
        return (ahead or 0) + 1

    def next_active(self, facility_id: int, start: datetime) -> WaitlistEntry | None:
        """Primul din listă care încă nu a primit o ofertă.

        Conturile suspendate (KAN-81) sunt sărite: nu s-ar putea autentifica pentru
        a accepta oferta, iar locul ar rămâne blocat până la expirare.
        """
        return self.db.scalars(
            select(WaitlistEntry)
            .join(User, User.id == WaitlistEntry.user_id)
            .where(
                WaitlistEntry.facility_id == facility_id,
                WaitlistEntry.start_time == start,
                WaitlistEntry.status == WaitlistStatus.ACTIVE,
                User.access_status == AccessStatus.ACTIVE,
            )
            .order_by(WaitlistEntry.id)
            .limit(1)
        ).first()

    def count_offered(self, facility_id: int, start: datetime) -> int:
        """Câte oferte așteaptă un răspuns pe acest interval."""
        return (
            self.db.scalar(
                select(func.count()).where(
                    WaitlistEntry.facility_id == facility_id,
                    WaitlistEntry.start_time == start,
                    WaitlistEntry.status == WaitlistStatus.OFFERED,
                )
            )
            or 0
        )

    def open_slots_from(
        self, facility_id: int, now: datetime
    ) -> list[tuple[datetime, datetime]]:
        """Intervalele viitoare ale facilității pe care încă așteaptă cineva
        (KAN-82: li se oferă locurile noi când crește capacitatea)."""
        rows = self.db.execute(
            select(WaitlistEntry.start_time, WaitlistEntry.end_time)
            .where(
                WaitlistEntry.facility_id == facility_id,
                WaitlistEntry.status.in_(OPEN_STATUSES),
                WaitlistEntry.start_time > now,
            )
            .distinct()
            .order_by(WaitlistEntry.start_time, WaitlistEntry.end_time)
        )
        return [(start, end) for start, end in rows]

    def list_open_for_facility(self, facility_id: int) -> list[WaitlistEntry]:
        """Toate intrările încă deschise ale facilității (KAN-82: se închid la
        dezactivare)."""
        return list(
            self.db.scalars(
                select(WaitlistEntry)
                .where(
                    WaitlistEntry.facility_id == facility_id,
                    WaitlistEntry.status.in_(OPEN_STATUSES),
                )
                .order_by(WaitlistEntry.id)
            )
        )

    def list_due(self, now: datetime) -> list[WaitlistEntry]:
        """Oferte expirate și intrări al căror interval a început deja."""
        return list(
            self.db.scalars(
                select(WaitlistEntry)
                .where(
                    WaitlistEntry.status.in_(OPEN_STATUSES),
                    or_(
                        WaitlistEntry.start_time <= now,
                        (WaitlistEntry.status == WaitlistStatus.OFFERED)
                        & (WaitlistEntry.offer_expires_at <= now),
                    ),
                )
                .order_by(WaitlistEntry.id)
            )
        )

    def list_open_replacing(
        self, booking_id: int, exclude_id: int | None = None
    ) -> list[WaitlistEntry]:
        """Intrările deschise care ar muta aceeași rezervare."""
        query = select(WaitlistEntry).where(
            WaitlistEntry.replace_booking_id == booking_id,
            WaitlistEntry.status.in_(OPEN_STATUSES),
        )
        if exclude_id is not None:
            query = query.where(WaitlistEntry.id != exclude_id)
        return list(self.db.scalars(query))

    def count_open_by_slot(
        self, facility_id: int, start: datetime, end: datetime
    ) -> dict[datetime, int]:
        """Câte persoane așteaptă fiecare interval al facilității, în [start, end)."""
        rows = self.db.execute(
            select(WaitlistEntry.start_time, func.count())
            .where(
                WaitlistEntry.facility_id == facility_id,
                WaitlistEntry.status.in_(OPEN_STATUSES),
                WaitlistEntry.start_time >= start,
                WaitlistEntry.start_time < end,
            )
            .group_by(WaitlistEntry.start_time)
        )
        return {start_time: count for start_time, count in rows}

    def waiting_user_ids(
        self, facility_id: int, start: datetime, end: datetime
    ) -> list[int]:
        """Cine (distinct) așteaptă un interval suprapus cu [start, end)."""
        return list(
            self.db.scalars(
                select(WaitlistEntry.user_id)
                .where(
                    WaitlistEntry.facility_id == facility_id,
                    WaitlistEntry.status.in_(OPEN_STATUSES),
                    WaitlistEntry.start_time < end,
                    WaitlistEntry.end_time > start,
                )
                .distinct()
                .order_by(WaitlistEntry.user_id)
            )
        )

    # ---------- vederea administratorului (KAN-80) ----------
    def list_admin(
        self, filters: AdminWaitlistFilters, page: int, page_size: int
    ) -> tuple[list[WaitlistEntry], int]:
        """Cei care încă așteaptă, în ordinea intervalului și a înscrierii."""
        query = self._admin_query(filters)
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            query.options(
                joinedload(WaitlistEntry.facility), joinedload(WaitlistEntry.user)
            )
            .order_by(
                WaitlistEntry.start_time, WaitlistEntry.facility_id, WaitlistEntry.id
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique()
        return list(items), total or 0

    def count_admin(self, filters: AdminWaitlistFilters) -> int:
        query = self._admin_query(filters)
        return self.db.scalar(select(func.count()).select_from(query.subquery())) or 0

    @staticmethod
    def _admin_query(f: AdminWaitlistFilters) -> Select:
        query = select(WaitlistEntry).where(WaitlistEntry.status.in_(OPEN_STATUSES))
        if f.facility_id is not None:
            query = query.where(WaitlistEntry.facility_id == f.facility_id)
        if f.user_id is not None:
            query = query.where(WaitlistEntry.user_id == f.user_id)
        if f.date_from is not None:
            query = query.where(
                WaitlistEntry.start_time >= datetime.combine(f.date_from, time.min)
            )
        if f.date_to is not None:
            next_day = datetime.combine(f.date_to + timedelta(days=1), time.min)
            query = query.where(WaitlistEntry.start_time < next_day)
        if f.q:
            name = searchable(func.concat(User.first_name, " ", User.last_name))
            query = query.join(User, User.id == WaitlistEntry.user_id).where(
                name.like(like_pattern(f.q), escape="\\")
            )
        return query
