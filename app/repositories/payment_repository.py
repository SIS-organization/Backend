"""Acces la tabelele `payments` și `refunds` (doar interogări SQL, fără reguli)."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.search import like_pattern, searchable
from app.models import (
    Booking,
    Payment,
    PaymentStatus,
    PriceTier,
    Refund,
    RefundStatus,
    User,
)
from app.repositories.booking_repository import booking_code_sql

# Plățile încă neîncasate, care se anulează odată cu rezervarea.
OPEN_STATUSES = (PaymentStatus.PENDING, PaymentStatus.FAILED)


@dataclass(frozen=True)
class PaymentFilters:
    """Filtrele din `GET /admin/payments` (toate opționale)."""

    status: PaymentStatus | None = None
    q: str | None = None  # nume, cod rezervare (USV-…) sau chitanță (CH-…)
    facility_id: int | None = None
    user_id: int | None = None
    date_from: date | None = None  # ziua creării plății, ora locală
    date_to: date | None = None


@dataclass(frozen=True)
class FacilityRevenue:
    """Încasările unei facilități într-o perioadă."""

    collected: Decimal = Decimal(0)
    refunded: Decimal = Decimal(0)
    reduced_count: int = 0
    full_count: int = 0

    @property
    def net(self) -> Decimal:
        return self.collected - self.refunded


def _with_details(query: Select) -> Select:
    """Încarcă rezervarea (cu facilitatea), plătitorul și rambursările."""
    return query.options(
        joinedload(Payment.booking).joinedload(Booking.facility),
        joinedload(Payment.user),
        selectinload(Payment.refunds),
    )


class PaymentRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, payment: Payment) -> Payment:
        self.db.add(payment)
        self.db.flush()
        return payment

    def add_refund(self, refund: Refund) -> Refund:
        self.db.add(refund)
        self.db.flush()
        return refund

    def get(self, payment_id: int) -> Payment | None:
        return self.db.scalar(
            _with_details(select(Payment)).where(Payment.id == payment_id)
        )

    def get_for_update(self, payment_id: int) -> Payment | None:
        """Plata, blocată până la commit: două rambursări simultane se așteaptă,
        iar a doua vede plata deja rambursată."""
        return self.db.scalar(
            _with_details(select(Payment))
            .where(Payment.id == payment_id)
            .with_for_update(of=Payment)
            .execution_options(populate_existing=True)
        )

    def get_by_booking_for_update(self, booking_id: int) -> Payment | None:
        """Plata unei rezervări (dacă există), blocată până la commit."""
        return self.db.scalar(
            _with_details(select(Payment))
            .where(Payment.booking_id == booking_id)
            .with_for_update(of=Payment)
            .execution_options(populate_existing=True)
        )

    def by_bookings(self, booking_ids: Iterable[int]) -> dict[int, Payment]:
        """Plățile unor rezervări, după id-ul rezervării."""
        ids = list(booking_ids)
        if not ids:
            return {}
        payments = self.db.scalars(select(Payment).where(Payment.booking_id.in_(ids)))
        return {p.booking_id: p for p in payments}

    # ---------- plățile utilizatorului ----------
    def list_for_user(
        self,
        user_id: int,
        status: PaymentStatus | None,
        page: int,
        page_size: int,
    ) -> tuple[list[Payment], int]:
        """Plățile unui utilizator, cele mai noi primele. (elemente, total)."""
        query = select(Payment).where(Payment.user_id == user_id)
        if status is not None:
            query = query.where(Payment.status == status)
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            _with_details(query)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique()
        return list(items), total or 0

    def lock_expired(self, now: datetime, limit: int) -> list[Payment]:
        """Plățile neîncasate al căror termen a trecut, blocate. `SKIP LOCKED`:
        o plată în curs de încasare (blocată de confirmare) este sărită acum și
        reverificată la runda următoare."""
        return list(
            self.db.scalars(
                _with_details(select(Payment))
                .where(Payment.status.in_(OPEN_STATUSES), Payment.expires_at <= now)
                .order_by(Payment.expires_at, Payment.id)
                .limit(limit)
                .with_for_update(of=Payment, skip_locked=True)
            ).unique()
        )

    # ---------- lista administratorului ----------
    def list_page(
        self, filters: PaymentFilters, page: int, page_size: int
    ) -> tuple[list[Payment], int]:
        """Plățile filtrate, cele mai noi primele. Returnează (elemente, total)."""
        query = self._filtered(filters)
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            _with_details(query)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).unique()
        return list(items), total or 0

    def list_all(self, filters: PaymentFilters, limit: int) -> list[Payment]:
        """Toate plățile filtrate (pentru export), cel mult `limit`."""
        return list(
            self.db.scalars(
                _with_details(self._filtered(filters))
                .order_by(Payment.created_at, Payment.id)
                .limit(limit)
            ).unique()
        )

    def totals(self, filters: PaymentFilters) -> tuple[Decimal, Decimal]:
        """(încasat, rambursat) pentru plățile filtrate. Încasat = suma plăților
        care au fost plătite (inclusiv cele rambursate ulterior)."""
        ids = self._filtered(filters).with_only_columns(Payment.id).subquery()
        collected, refunded = self.db.execute(
            select(
                func.coalesce(
                    func.sum(Payment.amount).filter(Payment.paid_at.is_not(None)), 0
                ),
                func.coalesce(func.sum(Payment.refunded_amount), 0),
            ).where(Payment.id.in_(select(ids.c.id)))
        ).one()
        return Decimal(collected), Decimal(refunded)

    @staticmethod
    def _filtered(f: PaymentFilters) -> Select:
        query = select(Payment).join(Booking, Booking.id == Payment.booking_id)
        if f.status is not None:
            query = query.where(Payment.status == f.status)
        if f.facility_id is not None:
            query = query.where(Booking.facility_id == f.facility_id)
        if f.user_id is not None:
            query = query.where(Payment.user_id == f.user_id)
        if f.date_from is not None:
            query = query.where(
                Payment.created_at >= datetime.combine(f.date_from, time.min)
            )
        if f.date_to is not None:
            next_day = datetime.combine(f.date_to + timedelta(days=1), time.min)
            query = query.where(Payment.created_at < next_day)
        if f.q:
            pattern = like_pattern(f.q)
            name = searchable(func.concat(User.first_name, " ", User.last_name))
            query = query.join(User, User.id == Payment.user_id).where(
                name.like(pattern, escape="\\")
                | searchable(booking_code_sql()).like(pattern, escape="\\")
                | searchable(func.coalesce(Payment.receipt_number, "")).like(
                    pattern, escape="\\"
                )
            )
        return query

    # ---------- raport ----------
    def revenue_by_facility(
        self, start: datetime, end: datetime, facility_id: int | None = None
    ) -> dict[int, FacilityRevenue]:
        """Pe facilitate: încasat (plătite în [start, end)), rambursat (rambursări
        încheiate în [start, end)) și câte plăți la preț redus / întreg."""
        paid = (
            select(
                Booking.facility_id,
                func.coalesce(func.sum(Payment.amount), 0),
                func.count().filter(Payment.price_tier == PriceTier.REDUCED),
                func.count().filter(Payment.price_tier == PriceTier.FULL),
            )
            .join(Booking, Booking.id == Payment.booking_id)
            .where(Payment.paid_at >= start, Payment.paid_at < end)
            .group_by(Booking.facility_id)
        )
        refunded = (
            select(Booking.facility_id, func.coalesce(func.sum(Refund.amount), 0))
            .join(Payment, Payment.id == Refund.payment_id)
            .join(Booking, Booking.id == Payment.booking_id)
            .where(
                Refund.status == RefundStatus.SUCCEEDED,
                Refund.completed_at >= start,
                Refund.completed_at < end,
            )
            .group_by(Booking.facility_id)
        )
        if facility_id is not None:
            paid = paid.where(Booking.facility_id == facility_id)
            refunded = refunded.where(Booking.facility_id == facility_id)

        result: dict[int, FacilityRevenue] = {}
        for fid, total, reduced, full in self.db.execute(paid):
            result[fid] = FacilityRevenue(Decimal(total), Decimal(0), reduced, full)
        for fid, total in self.db.execute(refunded):
            old = result.get(fid, FacilityRevenue())
            result[fid] = FacilityRevenue(
                old.collected, Decimal(total), old.reduced_count, old.full_count
            )
        return result
