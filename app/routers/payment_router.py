"""`/payments` – plățile utilizatorului curent: lista, detaliile, plata și chitanța.

Fiecare utilizator vede doar plățile lui (plata altcuiva → 404). Răspunsurile au
`Cache-Control: no-store` (date de plată).
"""

import math
from typing import Annotated

from fastapi import APIRouter, Header, Path, Query, Response

from app.models import PaymentStatus
from app.routers.dependencies import CurrentUser, DbSession
from app.schemas.payment import PaymentConfirm, PaymentOut, PaymentPage
from app.services.payment_flow_service import PaymentFlowService
from app.services.payment_service import PaymentService

router = APIRouter(prefix="/payments", tags=["Payments"])

# Un număr pozitiv care încape în coloana `integer` din PostgreSQL.
PaymentId = Annotated[int, Path(ge=1, le=2_147_483_647)]
NO_STORE = {"Cache-Control": "no-store"}


@router.get(
    "",
    response_model=PaymentPage,
    summary="Plățile mele",
    description="Istoricul plăților utilizatorului curent, cele mai noi primele.",
)
def list_my_payments(
    user: CurrentUser,
    db: DbSession,
    response: Response,
    status: PaymentStatus | None = None,
    page: Annotated[int, Query(ge=1, le=10_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, alias="pageSize")] = 20,
) -> PaymentPage:
    items, total = PaymentFlowService(db).list_mine(user, status, page, page_size)
    response.headers.update(NO_STORE)
    return PaymentPage(
        items=items,
        page=page,
        page_size=page_size,
        total_items=total,
        total_pages=math.ceil(total / page_size),
    )


@router.get("/{payment_id}", response_model=PaymentOut, summary="Detaliile plății")
def get_my_payment(
    payment_id: PaymentId, user: CurrentUser, db: DbSession, response: Response
) -> PaymentOut:
    response.headers.update(NO_STORE)
    return PaymentService.present(PaymentFlowService(db).get_mine(user, payment_id))


@router.post(
    "/{payment_id}/confirm",
    response_model=PaymentOut,
    summary="Plătește rezervarea",
    description=(
        "Încasează plata cu `paymentMethodToken` (emis de procesator; tokenuri de "
        "test: `tok_visa`, `tok_mastercard` reușesc, `tok_declined`, "
        "`tok_insufficient_funds`, `tok_expired_card` sunt refuzate). Card refuzat → "
        "402 `PAYMENT_DECLINED` (se poate încerca din nou până la `expiresAt`); "
        "expirată → 409 `PAYMENT_EXPIRED`; deja plătită → 409 "
        "`PAYMENT_ALREADY_COMPLETED` (sau plata, dacă `Idempotency-Key` este cel al "
        "plății reușite); prea multe încercări → 429."
    ),
)
def confirm_payment(
    payment_id: PaymentId,
    body: PaymentConfirm,
    user: CurrentUser,
    db: DbSession,
    response: Response,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", max_length=100)
    ] = None,
) -> PaymentOut:
    payment = PaymentFlowService(db).confirm(
        user, payment_id, body.payment_method_token, idempotency_key
    )
    response.headers.update(NO_STORE)
    return PaymentService.present(payment)


@router.get(
    "/{payment_id}/receipt",
    summary="Chitanța plății (PDF)",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "Chitanța."}},
)
def get_receipt(payment_id: PaymentId, user: CurrentUser, db: DbSession) -> Response:
    content, name = PaymentFlowService(db).receipt(user, payment_id)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}"', **NO_STORE},
    )
