"""`/facility-reports` – sesizările utilizatorului curent (KAN-109).

Fiecare utilizator vede doar sesizările lui (a altcuiva → 404). Fotografia se
încarcă separat, ca fișier (corpul cererii = imaginea).
"""

import math
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status

from app.core.exceptions import AppError
from app.models import ReportStatus
from app.models.facility_feedback import PHOTO_CONTENT_TYPES, PHOTO_MAX_BYTES
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.facility_report import (
    FacilityReportCreate,
    FacilityReportOut,
    FacilityReportPage,
)
from app.services.facility_report_service import FacilityReportService

router = APIRouter(prefix="/facility-reports", tags=["Facility reports"])

ReportId = Annotated[int, Path(ge=1, le=2_147_483_647)]


async def photo_body(request: Request) -> bytes:
    """Corpul cererii (imaginea), citit pe bucăți și oprit la 2 MB: un fișier
    uriaș nu ajunge niciodată întreg în memorie."""
    too_large = AppError(
        "Fotografia are cel mult 2 MB.",
        code="PHOTO_TOO_LARGE",
        status_code=413,
        title="Payload Too Large",
    )
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > PHOTO_MAX_BYTES:
        raise too_large
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > PHOTO_MAX_BYTES:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


@router.post(
    "",
    response_model=FacilityReportOut,
    status_code=status.HTTP_201_CREATED,
    summary="Trimite o sesizare",
    description=(
        "„Plasa porții este ruptă.” `description` 10–1000 de caractere; `bookingId` "
        "opțional (rezervarea ta, la aceeași facilitate, altfel 422 "
        "`INVALID_BOOKING`). Cel mult 10 sesizări în 24 de ore (429 "
        "`REPORT_LIMIT_REACHED`). Sesizarea apare imediat la administrator, cu "
        "starea `new`. Fotografia se adaugă apoi cu `PUT /facility-reports/{id}/photo`."
    ),
)
def create_report(
    body: FacilityReportCreate, response: Response, user: CurrentUser, db: DbSession
) -> FacilityReportOut:
    report = FacilityReportService(db).create(user, body)
    response.headers["Location"] = f"/v1/facility-reports/{report.id}"
    return FacilityReportService.present(report)


@router.get("", response_model=FacilityReportPage, summary="Sesizările mele")
def list_my_reports(
    user: CurrentUser,
    db: DbSession,
    report_status: Annotated[ReportStatus | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> FacilityReportPage:
    """Sesizările utilizatorului curent, cele mai noi primele."""
    items, total = FacilityReportService(db).list_mine(
        user, report_status, page, page_size
    )
    return FacilityReportPage(
        items=[FacilityReportService.present(r) for r in items],
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.get(
    "/{report_id}", response_model=FacilityReportOut, summary="Detaliile sesizării"
)
def get_my_report(
    report_id: ReportId, user: CurrentUser, db: DbSession
) -> FacilityReportOut:
    return FacilityReportService.present(
        FacilityReportService(db).get_mine(user, report_id)
    )


@router.put(
    "/{report_id}/photo",
    response_model=FacilityReportOut,
    summary="Adaugă (sau înlocuiește) fotografia",
    description=(
        "Corpul cererii este imaginea, cu `Content-Type` `image/jpeg`, `image/png` "
        "sau `image/webp`, cel mult 2 MB (413 `PHOTO_TOO_LARGE`). Conținutul este "
        "verificat: un fișier care nu este imaginea declarată → 422 `INVALID_PHOTO`. "
        "Doar cât timp sesizarea este nouă (409 `REPORT_NOT_EDITABLE`)."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                media: {"schema": {"type": "string", "format": "binary"}}
                for media in PHOTO_CONTENT_TYPES
            },
        }
    },
)
def upload_photo(
    report_id: ReportId,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    data: Annotated[bytes, Depends(photo_body)],
) -> FacilityReportOut:
    report = FacilityReportService(db).set_photo(
        user, report_id, request.headers.get("content-type"), data
    )
    return FacilityReportService.present(report)


@router.get(
    "/{report_id}/photo",
    summary="Fotografia sesizării",
    description="Pentru autorul sesizării și pentru administratori.",
    response_class=Response,
    responses={
        200: {"content": {media: {} for media in PHOTO_CONTENT_TYPES}},
        404: {"description": "Sesizarea sau fotografia nu există."},
    },
)
def get_photo(report_id: ReportId, user: CurrentUser, db: DbSession) -> Response:
    content, media_type = FacilityReportService(db).photo(user, report_id)
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'inline; filename="sesizare-{report_id}"',
            # Imaginea nu poate rula nimic, chiar dacă ar fi deschisă direct.
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )
