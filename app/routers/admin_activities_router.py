"""KAN-55: `/admin/activities` – cursurile și evenimentele universității.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

import math
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Body, Query, Response, status

from app.core.exceptions import AppError
from app.models import ActivityType
from app.repositories.activity_repository import ActivityFilters
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.activity import (
    ActivityCreate,
    ActivityOut,
    ActivityPage,
    ActivityPreviewOut,
)
from app.schemas.activity_import import ImportPreviewOut, ImportResultOut
from app.services.activity_import_service import ActivityImportService
from app.services.activity_service import ActivityService

router = APIRouter(prefix="/activities", tags=["Admin – Activități"])


@router.get("", response_model=ActivityPage, summary="Lista activităților USV")
def list_activities(
    db: DbSession,
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    facility_id: Annotated[int | None, Query(alias="facilityId", ge=1)] = None,
    activity_type: Annotated[ActivityType | None, Query(alias="type")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> ActivityPage:
    """Activitățile cu apariții între `from` și `to`, în ordinea începerii."""
    if date_from and date_to and date_to < date_from:
        raise AppError(
            "Data `to` nu poate fi înaintea datei `from`.", code="VALIDATION_ERROR"
        )
    service = ActivityService(db)
    filters = ActivityFilters(
        date_from=date_from,
        date_to=date_to,
        facility_id=facility_id,
        type=activity_type,
    )
    items, total = service.list_page(filters, page, page_size)
    return ActivityPage(
        items=[service.present(a) for a in items],
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.post(
    "/preview",
    response_model=ActivityPreviewOut,
    summary="Verifică intervalul activității (pasul „Verificare și publicare”)",
)
def preview_activity(
    body: ActivityCreate,
    db: DbSession,
    # Extensie față de Swagger: la editare, activitatea nu se suprapune cu ea însăși.
    activity_id: Annotated[
        int | None,
        Query(alias="activityId", ge=1, description="Activitatea editată (opțional)"),
    ] = None,
) -> ActivityPreviewOut:
    """Rezervările afectate și suprapunerile. Nu modifică nimic."""
    return ActivityService(db).preview(body, activity_id)


@router.post(
    "",
    response_model=ActivityOut,
    status_code=status.HTTP_201_CREATED,
    summary="Adaugă activitate USV (curs / eveniment)",
)
def create_activity(
    body: ActivityCreate, response: Response, admin: CurrentUser, db: DbSession
) -> ActivityOut:
    """Publică activitatea; intervalul nu mai poate fi rezervat.

    Rezervări suprapuse → 409 ACTIVITY_CONFLICTS_WITH_BOOKINGS (sau anulate, cu
    `resolveConflicts=true`); altă activitate / mentenanță → 409
    ACTIVITY_OVERLAPS_ACTIVITY.
    """
    service = ActivityService(db)
    activity = service.create(admin, body)
    response.headers["Location"] = f"/v1/admin/activities/{activity.id}"
    return service.present(activity)


# ---------- KAN-106: importul orarului din CSV ----------
# Corpul cererii este conținutul fișierului CSV (`Content-Type: text/csv`).
CsvFile = Annotated[
    bytes,
    Body(
        media_type="text/csv",
        description=(
            "Conținutul fișierului CSV. Antet: nume;tip;facilitate;organizator;data;"
            "ora_inceput;ora_sfarsit;repetare;pana_la;mesaj_calendar (ultimele trei "
            "opționale). Separator `;` sau `,`; UTF-8 sau Windows-1250; cel mult "
            "512 KB și 500 de rânduri."
        ),
    ),
]


@router.post(
    "/import/preview",
    response_model=ImportPreviewOut,
    summary="Verifică un orar CSV înainte de import",
    description=(
        "Fiecare rând este verificat cu aceleași reguli ca la adăugarea manuală, "
        "plus suprapunerile dintre rândurile fișierului. Nu modifică nimic. Rândurile "
        "au `status`: `ok`, `conflict` (rezervări suprapuse, anulate la import cu "
        "`resolveConflicts=true`) sau `error` (cu motivele în `errors`). Fișier prea "
        "mare → 413 `FILE_TOO_LARGE`; antet greșit → 422 `INVALID_CSV_HEADER`; gol → "
        "422 `EMPTY_FILE`; peste 500 de rânduri → 422 `TOO_MANY_ROWS`."
    ),
)
def preview_import(db: DbSession, data: CsvFile = b"") -> ImportPreviewOut:
    """Previzualizarea importului (nu modifică nimic)."""
    return ActivityImportService(db).preview(data)


@router.post(
    "/import",
    response_model=ImportResultOut,
    status_code=status.HTTP_201_CREATED,
    summary="Importă orarul din CSV",
    description=(
        "Creează toate activitățile din fișier, într-o singură tranzacție (totul sau "
        "nimic). Rânduri cu erori → 422 `IMPORT_HAS_ERRORS`; rezervări suprapuse fără "
        "`resolveConflicts=true` → 409 `ACTIVITY_CONFLICTS_WITH_BOOKINGS`; cu "
        "`resolveConflicts=true` rezervările sunt anulate, titularii anunțați și "
        "plățile rambursate, ca la adăugarea manuală."
    ),
)
def import_activities(
    admin: CurrentUser,
    db: DbSession,
    # Fără corp → 422 EMPTY_FILE (în formatul aplicației, nu 400 generic).
    data: CsvFile = b"",
    resolve_conflicts: Annotated[bool, Query(alias="resolveConflicts")] = False,
) -> ImportResultOut:
    """Importul orarului."""
    return ActivityImportService(db).import_file(admin, data, resolve_conflicts)


@router.get(
    "/{activity_id}", response_model=ActivityOut, summary="Detaliile unei activități"
)
def get_activity(activity_id: int, db: DbSession) -> ActivityOut:
    service = ActivityService(db)
    return service.present(service.get(activity_id))


@router.put(
    "/{activity_id}", response_model=ActivityOut, summary="Editează activitatea"
)
def update_activity(
    activity_id: int, body: ActivityCreate, admin: CurrentUser, db: DbSession
) -> ActivityOut:
    """Aceleași reguli ca la creare. O activitate începută își poate schimba doar
    detaliile și ora de sfârșit (altfel 422 ACTIVITY_ALREADY_STARTED)."""
    service = ActivityService(db)
    return service.present(service.update(admin, activity_id, body))


@router.delete(
    "/{activity_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Anulează activitatea",
)
def cancel_activity(
    activity_id: int,
    admin: CurrentUser,
    db: DbSession,
    scope: Annotated[
        Literal["this_occurrence", "this_and_following", "series"],
        Query(description="Pentru activități recurente."),
    ] = "this_occurrence",
) -> Response:
    """Eliberează numai intervalele viitoare: următoarea apariție
    (`this_occurrence`) sau toate (`this_and_following`, `series`)."""
    ActivityService(db).cancel(admin, activity_id, scope)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
