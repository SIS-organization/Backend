"""KAN-81: `/admin/users` – directorul de utilizatori și accesul conturilor.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
"""

import math
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Response

from app.core.search import SEARCH_MAX
from app.core.time import now_local
from app.models import AccessStatus, UserRole
from app.repositories.user_repository import AdminUserFilters
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.admin_user import (
    AccessUpdate,
    AdminUserPage,
    AdminUserProfile,
    UserBookingsPage,
)
from app.schemas.user import UserOut
from app.services.admin_user_service import AdminUserService
from app.services.user_service import UserService

router = APIRouter(prefix="/users", tags=["Admin – Utilizatori"])

Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=100, alias="pageSize")]


@router.get(
    "",
    response_model=AdminUserPage,
    summary="Utilizatori",
    description=(
        "Directorul: căutare după nume sau e-mail (fără diferență între litere mari "
        "și diacritice), filtre pe rol și stare de acces, cota lunară a fiecăruia. "
        "`totals` sunt pentru toată comunitatea, fără filtre. Rolul vine din SSO și "
        "**nu** se atribuie manual."
    ),
)
def list_users(
    db: DbSession,
    q: Annotated[
        str | None, Query(max_length=SEARCH_MAX, description="Nume sau e-mail")
    ] = None,
    role: UserRole | None = None,
    access_status: Annotated[AccessStatus | None, Query(alias="accessStatus")] = None,
    page: Page = 1,
    page_size: PageSize = 20,
) -> AdminUserPage:
    filters = AdminUserFilters(
        q=(q or "").strip() or None, role=role, access_status=access_status
    )
    rows, total, totals = AdminUserService(db).list_page(filters, page, page_size)
    return AdminUserPage(
        items=rows,
        totals=totals,
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.get(
    "/export",
    summary="Exportă utilizatorii",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "Fișierul CSV."}},
)
def export_users(
    db: DbSession,
    # Swagger prevede și `xlsx`; deocamdată doar CSV (`xlsx` → 400).
    export_format: Annotated[Literal["csv"], Query(alias="format")] = "csv",
) -> Response:
    """Toți utilizatorii (contractul nu are filtre la export), CSV pentru Excel."""
    content = AdminUserService(db).export_csv()
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="utilizatori-{now_local():%Y-%m-%d}.csv"'
            ),
            # Lista conține date personale: nu rămâne în cache-ul browserului.
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/{user_id}",
    response_model=AdminUserProfile,
    summary="Profil utilizator (admin)",
    description=(
        "Accesul la profil este înregistrat în jurnal (`user_profile_viewed`, cel "
        "mult o dată la 10 minute pentru același profil). Se afișează doar datele "
        "necesare gestiunii bazei sportive."
    ),
)
def get_user(user_id: int, admin: CurrentUser, db: DbSession) -> AdminUserProfile:
    return AdminUserService(db).profile(admin, user_id)


@router.get(
    "/{user_id}/bookings",
    response_model=UserBookingsPage,
    summary="Rezervările unui utilizator",
)
def get_user_bookings(
    user_id: int, db: DbSession, page: Page = 1, page_size: PageSize = 20
) -> UserBookingsPage:
    items, total = AdminUserService(db).bookings_page(user_id, page, page_size)
    return UserBookingsPage(
        items=items,
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.patch(
    "/{user_id}/access",
    response_model=UserOut,
    summary="Suspendă / reactivează accesul unui cont",
    description=(
        "Motivul (3–300 de caractere) este obligatoriu. Nu modifică identitatea "
        "instituțională, rolul sau cota. Un cont suspendat primește imediat 403 "
        "ACCOUNT_SUSPENDED la autentificare și pe orice endpoint. Conturile de "
        "administrator nu se pot schimba (409 ADMIN_ACCESS_PROTECTED), nici cele "
        "neconfirmate (409 ACCOUNT_UNVERIFIED); aceeași stare → 409 ACCESS_UNCHANGED. "
        "Acțiunea se înregistrează în jurnal."
    ),
)
def update_access(
    user_id: int, body: AccessUpdate, admin: CurrentUser, db: DbSession
) -> UserOut:
    user = AdminUserService(db).change_access(admin, user_id, body.status, body.reason)
    return UserService.present(user)
