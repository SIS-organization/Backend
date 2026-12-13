"""Scheme pentru gradul de ocupare al facilităților (KAN-112).

Unitatea de măsură este „ora-loc”: o oră din programul unei facilități, pentru
un loc (o facilitate cu capacitatea 4, ex. bazinul cu 4 culoare, are 4 ore-loc
în fiecare oră). Gradul de ocupare = ore-loc rezervate / ore-loc disponibile,
în procente; orele blocate (activități USV, mentenanță) nu sunt disponibile.
"""

from datetime import date

from app.schemas.common import CamelModel


class OccupancyTotals(CamelModel):
    """Totalurile unei perioade, ale unei zile sau ale unei celule."""

    places: int  # ore-loc din program
    blocked: int  # ore-loc blocate (activități USV, mentenanță)
    available: int  # places - blocked
    booked: int  # ore-loc rezervate (rezervări neanulate)
    free: int  # available - booked
    rate: float | None  # booked / available, în procente (None fără ore disponibile)


class DayOccupancy(OccupancyTotals):
    date: date
    weekday: int  # 1 = luni … 7 = duminică


class HourOccupancy(OccupancyTotals):
    hour: str  # ora de început, ex. „18:00”


class WeekdayOccupancy(OccupancyTotals):
    weekday: int
    label: str  # „Luni”


class HeatmapCell(OccupancyTotals):
    """O celulă din harta „zi a săptămânii × oră”."""

    weekday: int
    label: str
    hour: str


class FacilityOccupancy(CamelModel):
    facility_id: int
    name: str
    capacity: int
    opening_time: str
    closing_time: str
    totals: OccupancyTotals
    days: list[DayOccupancy]
    by_weekday: list[WeekdayOccupancy]
    by_hour: list[HourOccupancy]
    heatmap: list[HeatmapCell]
    # Cele mai aglomerate și cele mai goale intervale (zi × oră, cu ore disponibile).
    busiest: list[HeatmapCell]
    quietest: list[HeatmapCell]


class OccupancyReport(CamelModel):
    date_from: date
    date_to: date
    overall: OccupancyTotals  # toate facilitățile din raport
    facilities: list[FacilityOccupancy]
