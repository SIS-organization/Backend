"""`/admin/payments` – plățile campusului, rambursarea manuală și exportul.

Routerul este inclus în `admin_router.router`, deci moștenește garda
`require_admin` (401 fără autentificare, 403 pentru ne-administratori).
Plățile conțin date personale: răspunsurile și exporturile au
`Cache-Control: no-store`.
"""

import math
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Response

from app.core.exceptions import AppError
from app.core.search import SEARCH_MAX
from app.models import PaymentStatus
from app.repositories.payment_repository import PaymentFilters
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.payment import (
    AdminPaymentDetails,
    AdminPaymentPage,
    AdminRefundRequest,
    PaymentOut,
)
from app.services.payment_service import PDF_TYPE, XLSX_TYPE, PaymentService

router = APIRouter(prefix="/payments", tags=["Admin – Plăți"])

# Un număr pozitiv care încape în coloana `integer` din PostgreSQL.
PaymentId = Annotated[int, Path(ge=1, le=2_147_483_647)]
IdFilter = Annotated[int | None, Query(ge=1, le=2_147_483_647)]
DateFrom = Annotated[date | None, Query(alias="from", description="YYYY-MM-DD")]
DateTo = Annotated[date | None, Query(alias="to", description="YYYY-MM-DD")]
NO_STORE = {"Cache-Control": "no-store"}


def _filters(
    status: PaymentStatus | None,
    q: str | None,
    facility_id: int | None,
    user_id: int | None,
    date_from: date | None,
    date_to: date | None,
) -> PaymentFilters:
    """Filtrele cererii, cu perioada verificată (`to` nu înaintea lui `from`)."""
    if date_from and date_to and date_to < date_from:
        raise AppError(
            "Data `to` nu poate fi înaintea datei `from`.", code="VALIDATION_ERROR"
        )
    return PaymentFilters(
        status=status,
        q=(q or "").strip() or None,
        facility_id=facility_id,
        user_id=user_id,
        date_from=date_from,
        date_to=date_to,
    )


@router.get(
    "",
    response_model=AdminPaymentPage,
    summary="Plățile campusului",
    description=(
        "Toate plățile, cele mai noi primele, cu căutare după nume, cod de rezervare "
        "sau număr de chitanță. `from` / `to` = ziua creării plății. `totals` = "
        "încasat, rambursat și net pentru filtrele aplicate (toate paginile)."
    ),
)
def list_payments(
    db: DbSession,
    response: Response,
    status: PaymentStatus | None = None,
    q: Annotated[
        str | None,
        Query(max_length=SEARCH_MAX, description="Nume, USV-… sau CH-…"),
    ] = None,
    facility_id: Annotated[IdFilter, Query(alias="facilityId")] = None,
    user_id: Annotated[IdFilter, Query(alias="userId")] = None,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> AdminPaymentPage:
    filters = _filters(status, q, facility_id, user_id, date_from, date_to)
    items, total, totals = PaymentService(db).list_page(filters, page, page_size)
    response.headers.update(NO_STORE)
    return AdminPaymentPage(
        items=items,
        totals=totals,
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.get(
    "/export",
    summary="Exportă plățile",
    response_class=Response,
    description=(
        "Plățile create în perioadă (`from` și `to` obligatorii, cel mult 366 de "
        "zile), ca `csv` (Excel, separator „;”), `xlsx` sau `pdf`, cu totalurile la "
        "final. Conține date personale: `Cache-Control: no-store`."
    ),
    responses={
        200: {
            "content": {"text/csv": {}, XLSX_TYPE: {}, PDF_TYPE: {}},
            "description": "Fișierul.",
        }
    },
)
def export_payments(
    db: DbSession,
    date_from: Annotated[date, Query(alias="from", description="YYYY-MM-DD")],
    date_to: Annotated[date, Query(alias="to", description="YYYY-MM-DD")],
    export_format: Annotated[Literal["csv", "xlsx", "pdf"], Query(alias="format")],
    status: PaymentStatus | None = None,
    facility_id: Annotated[IdFilter, Query(alias="facilityId")] = None,
) -> Response:
    filters = _filters(status, None, facility_id, None, date_from, date_to)
    content, media_type = PaymentService(db).export_file(filters, export_format)
    name = f"plati-{date_from.isoformat()}-{date_to.isoformat()}.{export_format}"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{name}"', **NO_STORE},
    )


@router.get(
    "/{payment_id}",
    response_model=AdminPaymentDetails,
    summary="Detaliile plății (admin)",
    description="Plata cu titularul, rezervarea, rambursările și istoricul din jurnal.",
)
def get_payment(
    payment_id: PaymentId, db: DbSession, response: Response
) -> AdminPaymentDetails:
    response.headers.update(NO_STORE)
    return PaymentService(db).details(payment_id)


@router.post(
    "/{payment_id}/refund",
    response_model=PaymentOut,
    summary="Rambursează manual",
    description=(
        "Rambursare integrală a unei plăți `succeeded`, fără anularea rezervării. "
        "Motivul este obligatoriu (3–300 de caractere) și se scrie în jurnal "
        "(`payment_refunded`); titularul este anunțat în aplicație și pe e-mail. "
        "Plată neîncasată sau deja rambursată → 409 `PAYMENT_NOT_REFUNDABLE`."
    ),
)
def refund_payment(
    payment_id: PaymentId,
    body: AdminRefundRequest,
    admin: CurrentUser,
    db: DbSession,
    response: Response,
) -> PaymentOut:
    response.headers.update(NO_STORE)
    return PaymentService(db).refund(admin, payment_id, body.reason)
