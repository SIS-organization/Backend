"""Endpoint-uri pentru facilități."""

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Query

from app.routers.dependencies import DbSession
from app.schemas.availability import AvailabilityOut
from app.schemas.facility import FacilityList
from app.services.facility_service import FacilityService

router = APIRouter(prefix="/facilities", tags=["Facilities"])


@router.get("", response_model=FacilityList, summary="Lista facilităților")
def list_facilities(db: DbSession) -> FacilityList:
    facilities = FacilityService(db).list_all()
    return FacilityList(items=facilities)


@router.get(
    "/{facility_id}/availability",
    response_model=AvailabilityOut,
    summary="Disponibilitatea orară a unei facilități",
)
def get_availability(
    facility_id: int,
    db: DbSession,
    date_from: Annotated[
        dt.date | None, Query(alias="from", description="Prima zi (YYYY-MM-DD)")
    ] = None,
    date_to: Annotated[
        dt.date | None, Query(alias="to", description="Ultima zi (YYYY-MM-DD)")
    ] = None,
) -> AvailabilityOut:
    """Implicit: 7 zile începând de azi. Maximum 31 de zile."""
    slots = FacilityService(db).availability(facility_id, date_from, date_to)
    return AvailabilityOut(items=slots)
