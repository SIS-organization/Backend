"""Scheme pentru plăți și rambursări (Swagger: `Money`, `Payment`, `Refund`, …)."""

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import ConfigDict, StringConstraints, field_serializer

from app.core.time import to_api
from app.models.enums import (
    CancellationSource,
    PaymentStatus,
    PriceTier,
    RefundStatus,
    UserRole,
)
from app.schemas.audit_log import AuditLogEntryOut
from app.schemas.common import CamelModel, PageMeta

CENT = Decimal("0.01")


class MoneyOut(CamelModel):
    """O sumă în lei (Swagger: Money). `amount` este număr JSON, cu 2 zecimale."""

    amount: Decimal
    currency: Literal["RON"] = "RON"

    @field_serializer("amount")
    def _as_number(self, value: Decimal) -> float:
        """Numărul din JSON (ex. 15.0); calculul rămâne exact, în `Decimal`."""
        return float(value.quantize(CENT, rounding=ROUND_HALF_UP))


def money(value: Decimal | int | None) -> MoneyOut:
    """`Decimal` → `MoneyOut` (None = 0 lei)."""
    return MoneyOut(amount=Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP))


class _Times(CamelModel):
    """Orele din răspuns primesc offsetul (ex. +02:00)."""

    @staticmethod
    def _iso(value: dt.datetime | None) -> str | None:
        return to_api(value).isoformat() if value is not None else None


class RefundOut(_Times):
    """O rambursare (Swagger: Refund)."""

    id: int
    payment_id: int
    amount: MoneyOut
    initiated_by: CancellationSource
    reason: str | None = None
    status: RefundStatus
    created_at: dt.datetime
    completed_at: dt.datetime | None = None

    @field_serializer("created_at", "completed_at")
    def _with_offset(self, value: dt.datetime | None) -> str | None:
        return self._iso(value)


class PaymentSummaryOut(_Times):
    """Plata, pe scurt, în interiorul unei rezervări (Swagger: PaymentSummary)."""

    id: int
    status: PaymentStatus
    amount: MoneyOut
    paid_at: dt.datetime | None = None
    refunded_amount: MoneyOut | None = None

    @field_serializer("paid_at")
    def _with_offset(self, value: dt.datetime | None) -> str | None:
        return self._iso(value)


class PaymentFacility(CamelModel):
    id: int
    name: str


class PaymentSlot(_Times):
    start_time: dt.datetime
    end_time: dt.datetime

    @field_serializer("start_time", "end_time")
    def _with_offset(self, value: dt.datetime) -> str | None:
        return self._iso(value)


class PaymentUser(CamelModel):
    id: int
    name: str
    role: UserRole


class CardOut(CamelModel):
    """Doar marca și ultimele 4 cifre (numărul complet nu ajunge la server)."""

    brand: str | None = None
    last4: str | None = None


class PaymentOut(_Times):
    """O plată (Swagger: Payment)."""

    id: int
    booking_id: int
    booking_code: str
    facility: PaymentFacility
    slot: PaymentSlot
    user: PaymentUser
    price_tier: PriceTier
    amount: MoneyOut
    status: PaymentStatus
    method: Literal["card"] = "card"
    card: CardOut | None = None
    failure_code: str | None = None
    failure_message: str | None = None
    attempts: int
    expires_at: dt.datetime | None = None
    paid_at: dt.datetime | None = None
    refunded_amount: MoneyOut | None = None
    refunds: list[RefundOut]
    receipt_number: str | None = None
    created_at: dt.datetime

    @field_serializer("expires_at", "paid_at", "created_at")
    def _with_offset(self, value: dt.datetime | None) -> str | None:
        return self._iso(value)


class AdminPaymentDetails(PaymentOut):
    """Plata văzută de administrator, cu istoricul din jurnal."""

    history: list[AuditLogEntryOut]


class PaymentTotals(CamelModel):
    """Totalurile pentru filtrele aplicate: încasat, rambursat, net."""

    collected: MoneyOut
    refunded: MoneyOut
    net: MoneyOut


class AdminPaymentPage(PageMeta):
    totals: PaymentTotals
    items: list[PaymentOut]


class PriceQuoteOut(_Times):
    """Cât ar costa o rezervare acum, pentru utilizatorul curent (PriceQuote)."""

    facility_id: int
    start_time: dt.datetime
    price_tier: PriceTier
    price: MoneyOut
    full_price: MoneyOut
    reduced_price: MoneyOut | None = None  # null pentru publicul extern
    reduced_remaining: int | None = None  # rezervări la preț redus rămase în lună
    payment_timeout_minutes: int
    note: str

    @field_serializer("start_time")
    def _with_offset(self, value: dt.datetime) -> str | None:
        return self._iso(value)


class PaymentConfirm(CamelModel):
    """Corpul pentru POST /payments/{id}/confirm: doar tokenul emis de procesator
    (numărul cardului nu ajunge la server). Câmpurile necunoscute sunt refuzate,
    ca nimeni să nu trimită din greșeală date de card."""

    model_config = ConfigDict(extra="forbid")

    payment_method_token: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=4, max_length=200, pattern=r"^[\w-]+$"
        ),
    ]


class PaymentPage(PageMeta):
    items: list[PaymentOut]


RefundReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)
]


class AdminRefundRequest(CamelModel):
    """Corpul pentru POST /admin/payments/{id}/refund: motivul este obligatoriu.
    Câmpurile necunoscute (ex. `amount`) sunt refuzate: rambursarea e integrală."""

    model_config = ConfigDict(extra="forbid")

    reason: RefundReason
