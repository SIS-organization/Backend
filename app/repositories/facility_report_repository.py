"""Acces la tabela `facility_reports` (KAN-109)."""

from datetime import datetime

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session, joinedload, undefer

from app.models import FacilityReport, ReportStatus


class FacilityReportRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, report: FacilityReport) -> FacilityReport:
        self.db.add(report)
        self.db.flush()
        return report

    def get(self, report_id: int, *, lock: bool = False) -> FacilityReport | None:
        """Sesizarea (fără fotografie); cu `lock`, blocată până la commit."""
        query = (
            select(FacilityReport)
            .options(
                joinedload(FacilityReport.facility), joinedload(FacilityReport.user)
            )
            .where(FacilityReport.id == report_id)
        )
        if lock:
            query = query.with_for_update(of=FacilityReport)
        return self.db.scalar(query)

    def get_with_photo(self, report_id: int) -> FacilityReport | None:
        """Sesizarea, cu fotografia citită (doar pentru descărcarea ei)."""
        return self.db.scalar(
            select(FacilityReport)
            .options(undefer(FacilityReport.photo))
            .where(FacilityReport.id == report_id)
        )

    def count_since(self, user_id: int, since: datetime) -> int:
        """Câte sesizări a trimis utilizatorul de la `since` (limita anti-spam)."""
        return (
            self.db.scalar(
                select(func.count(FacilityReport.id)).where(
                    FacilityReport.user_id == user_id,
                    FacilityReport.created_at >= since,
                )
            )
            or 0
        )

    def page(
        self,
        page: int,
        page_size: int,
        *,
        user_id: int | None = None,
        status: ReportStatus | None = None,
        facility_id: int | None = None,
    ) -> tuple[list[FacilityReport], int]:
        """O pagină de sesizări, cele mai noi primele. (elemente, total)."""
        query = self._filtered(user_id=user_id, status=status, facility_id=facility_id)
        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            query.options(
                joinedload(FacilityReport.facility), joinedload(FacilityReport.user)
            )
            .order_by(FacilityReport.created_at.desc(), FacilityReport.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(items), total or 0

    def totals(self, facility_id: int | None = None) -> dict[ReportStatus, int]:
        """Numărul sesizărilor pe stare (cu filtrul de facilitate)."""
        query = select(FacilityReport.status, func.count(FacilityReport.id)).group_by(
            FacilityReport.status
        )
        if facility_id is not None:
            query = query.where(FacilityReport.facility_id == facility_id)
        return dict(self.db.execute(query).all())

    @staticmethod
    def _filtered(
        *,
        user_id: int | None,
        status: ReportStatus | None,
        facility_id: int | None,
    ) -> Select:
        query = select(FacilityReport)
        if user_id is not None:
            query = query.where(FacilityReport.user_id == user_id)
        if status is not None:
            query = query.where(FacilityReport.status == status)
        if facility_id is not None:
            query = query.where(FacilityReport.facility_id == facility_id)
        return query
