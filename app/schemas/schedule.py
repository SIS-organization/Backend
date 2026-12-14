"""Schema pentru `GET /admin/schedule` (KAN-79, Swagger: AdminSchedule)."""

import datetime as dt
from typing import Literal

from pydantic import field_serializer

from app.core.time import to_api
from app.schemas.common import CamelModel
from app.schemas.facility import FacilityStatus
from app.schemas.incident import IncidentOut

# Felul blocării, cum îl colorează tabelul „Orarul universitar”.
BlockType = Literal["course", "event", "maintenance", "repair"]


class ScheduleFacility(CamelModel):
    """Cardul de stare al unei facilități pentru ziua aleasă."""

    facility_id: int
    name: str
    status: FacilityStatus
    status_label: str  # ex. „Reparație activă”
    note: str  # ex. „Astăzi · 14:00–16:00”


class ScheduleEntry(CamelModel):
    """Un rând din tabel: o apariție a unei activități sau o blocare."""

    start_time: dt.datetime
    end_time: dt.datetime
    title: str
    facility_id: int
    facility_name: str
    source: str  # ex. „Curs universitar · FEFS” sau „Incident INC-12”
    block_type: BlockType
    activity_id: int | None
    incident_id: int | None

    @field_serializer("start_time", "end_time")
    def _with_offset(self, value: dt.datetime) -> str:
        return to_api(value).isoformat()


class AdminScheduleOut(CamelModel):
    date: dt.date
    facilities: list[ScheduleFacility]
    entries: list[ScheduleEntry]
    # Închiderea de mentenanță afișată în orar (cea în desfășurare are prioritate).
    active_incident: IncidentOut | None
