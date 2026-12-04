"""Acces la tabela `blocked_slots`."""

from datetime import datetime, time

from sqlalchemy import Time, cast, func, or_, select
from sqlalchemy.orm import Session

from app.models import BlockedSlot


class BlockedSlotRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_overlapping(
        self, facility_id: int, start: datetime, end: datetime
    ) -> list[BlockedSlot]:
        """Toate intervalele blocate care se suprapun cu [start, end)."""
        return list(
            self.db.scalars(
                select(BlockedSlot).where(
                    BlockedSlot.facility_id == facility_id,
                    BlockedSlot.start_time < end,
                    BlockedSlot.end_time > start,
                )
            )
        )

    def find_overlapping(
        self, facility_id: int, start: datetime, end: datetime
    ) -> BlockedSlot | None:
        """Primul interval blocat care se suprapune cu [start, end)."""
        return self.db.scalars(
            select(BlockedSlot)
            .where(
                BlockedSlot.facility_id == facility_id,
                BlockedSlot.start_time < end,
                BlockedSlot.end_time > start,
            )
            .limit(1)
        ).first()

    def list_between(
        self, start: datetime, end: datetime, facility_id: int | None = None
    ) -> list[BlockedSlot]:
        """Intervalele blocate (toate facilitățile sau una) suprapuse cu [start, end),
        în ordinea începerii."""
        query = select(BlockedSlot).where(
            BlockedSlot.start_time < end, BlockedSlot.end_time > start
        )
        if facility_id is not None:
            query = query.where(BlockedSlot.facility_id == facility_id)
        return list(
            self.db.scalars(
                query.order_by(
                    BlockedSlot.start_time, BlockedSlot.facility_id, BlockedSlot.id
                )
            )
        )

    def find_closure_overlapping(
        self, facility_id: int, start: datetime, end: datetime
    ) -> BlockedSlot | None:
        """Prima blocare de mentenanță (nu activitate USV) suprapusă cu [start, end).

        Include și blocările vechi, fără incident, pentru că și ele închid facilitatea.
        """
        return self.db.scalars(
            select(BlockedSlot)
            .where(
                BlockedSlot.facility_id == facility_id,
                BlockedSlot.activity_id.is_(None),
                BlockedSlot.start_time < end,
                BlockedSlot.end_time > start,
            )
            .order_by(BlockedSlot.start_time, BlockedSlot.id)
            .limit(1)
        ).first()

    def add(self, slot: BlockedSlot) -> BlockedSlot:
        self.db.add(slot)
        self.db.flush()
        return slot

    def list_for_activity(self, activity_id: int) -> list[BlockedSlot]:
        """Aparițiile unei activități (KAN-55), în ordine cronologică."""
        return list(
            self.db.scalars(
                select(BlockedSlot)
                .where(BlockedSlot.activity_id == activity_id)
                .order_by(BlockedSlot.start_time)
            )
        )

    def get_for_incident(self, incident_id: int) -> BlockedSlot | None:
        """Intervalul blocat de o închidere de mentenanță (KAN-57)."""
        return self.db.scalars(
            select(BlockedSlot).where(BlockedSlot.incident_id == incident_id).limit(1)
        ).first()

    def delete(self, slot: BlockedSlot) -> None:
        """Eliberează intervalul (de exemplu o apariție anulată a unei activități)."""
        self.db.delete(slot)
        self.db.flush()

    def count_activities_outside_hours(
        self, facility_id: int, now: datetime, opening: time, closing: time
    ) -> int:
        """Câte apariții neîncheiate ale activităților USV (cursuri, evenimente) ies
        din programul [opening, closing] al facilității (KAN-82). Închiderile de
        mentenanță pot ține mai multe zile, deci nu contează aici."""
        return (
            self.db.scalar(
                select(func.count()).where(
                    BlockedSlot.facility_id == facility_id,
                    BlockedSlot.activity_id.is_not(None),
                    BlockedSlot.end_time > now,
                    or_(
                        cast(BlockedSlot.start_time, Time) < opening,
                        cast(BlockedSlot.end_time, Time) > closing,
                    ),
                )
            )
            or 0
        )
