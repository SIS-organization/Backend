"""Scheme pentru importul orarului universitar din CSV (KAN-106)."""

from datetime import datetime
from typing import Literal

from pydantic import field_serializer

from app.core.time import to_api
from app.schemas.activity import ActivityOut
from app.schemas.common import CamelModel
from app.schemas.payment import MoneyOut

RowStatus = Literal["ok", "conflict", "error"]


class ImportRowOut(CamelModel):
    """Un rând din fișier, după verificare.

    `status`: `ok` (se poate importa), `conflict` (are rezervări suprapuse, care
    s-ar anula cu `resolveConflicts=true`) sau `error` (nu se poate importa:
    date greșite sau suprapunere cu altă activitate / mentenanță / alt rând).
    """

    row: int  # numărul rândului în fișier (antetul este rândul 1)
    status: RowStatus
    name: str | None = None
    facility_id: int | None = None
    facility_name: str | None = None
    start_time: datetime | None = None  # prima apariție
    end_time: datetime | None = None
    occurrences: int = 0  # câte apariții (1 sau săptămânal)
    affected_bookings: int = 0
    errors: list[str] = []

    @field_serializer("start_time", "end_time")
    def _with_offset(self, value: datetime | None) -> str | None:
        return to_api(value).isoformat() if value is not None else None


class ImportPreviewOut(CamelModel):
    """Rezultatul verificării fișierului, fără nicio modificare în baza de date."""

    total_rows: int
    ok_rows: int
    conflict_rows: int
    error_rows: int
    # True dacă nu există rânduri cu erori (rezervările suprapuse se anulează doar
    # cu `resolveConflicts=true`).
    can_import: bool
    affected_bookings: int
    payments_to_refund: int
    refund_total: MoneyOut
    rows: list[ImportRowOut]


class ImportResultOut(CamelModel):
    """Activitățile create de import."""

    created: int
    cancelled_bookings: int
    activities: list[ActivityOut]
