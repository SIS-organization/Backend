"""Acces la tabela `university_activities` (doar interogări SQL)."""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from app.models import ActivityType, UniversityActivity


@dataclass(frozen=True)
class ActivityFilters:
    """Filtrele din `GET /admin/activities` (toate opționale)."""

    date_from: date | None = None
    date_to: date | None = None
    facility_id: int | None = None
    type: ActivityType | None = None


class ActivityRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def add(self, activity: UniversityActivity) -> UniversityActivity:
        self.db.add(activity)
        self.db.flush()
        return activity

    def get(self, activity_id: int) -> UniversityActivity | None:
        return self.db.get(UniversityActivity, activity_id)

    def get_for_update(self, activity_id: int) -> UniversityActivity | None:
        """Citește activitatea și o blochează până la commit (editări simultane)."""
        return self.db.scalar(
            select(UniversityActivity)
            .where(UniversityActivity.id == activity_id)
            .with_for_update()
        )

    def list_page(
        self, filters: ActivityFilters, page: int, page_size: int
    ) -> tuple[list[UniversityActivity], int]:
        """Activitățile care au apariții în perioada cerută, în ordinea începerii."""
        first_day = cast(UniversityActivity.start_time, Date)
        last_day = func.coalesce(UniversityActivity.recurrence_until, first_day)
        query = select(UniversityActivity)
        if filters.date_from is not None:
            query = query.where(last_day >= filters.date_from)
        if filters.date_to is not None:
            query = query.where(first_day <= filters.date_to)
        if filters.facility_id is not None:
            query = query.where(UniversityActivity.facility_id == filters.facility_id)
        if filters.type is not None:
            query = query.where(UniversityActivity.type == filters.type)

        total = self.db.scalar(select(func.count()).select_from(query.subquery()))
        items = self.db.scalars(
            query.order_by(UniversityActivity.start_time, UniversityActivity.id)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return list(items), total or 0
