"""Procesatorul de plăți cu cardul (simulat).

Frontend-ul trimite datele cardului direct procesatorului, care întoarce un
`paymentMethodToken` de unică folosință; acest API primește doar tokenul, deci
numărul cardului, data expirării și CVV-ul nu ajung niciodată la server.

Procesatorul simulat acceptă tokenurile de test din Swagger:
  tok_visa, tok_mastercard → plată reușită;
  tok_declined, tok_insufficient_funds, tok_expired_card → card refuzat.
Orice alt token este refuzat ca metodă de plată invalidă. Un procesator real se
adaugă implementând `charge` și întorcându-l din `get_processor()`.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class Charge:
    """O încasare reușită: doar marca și ultimele 4 cifre ale cardului."""

    brand: str
    last4: str


class CardDeclinedError(Exception):
    """Plata a fost refuzată. `code` este stabil (pentru frontend), `message` se
    afișează utilizatorului."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class Processor(Protocol):
    def charge(self, token: str, amount: Decimal) -> Charge:
        """Încasează `amount` lei cu tokenul; `CardDeclinedError` la refuz."""
        ...


_SUCCESS = {
    "tok_visa": Charge("visa", "4242"),
    "tok_mastercard": Charge("mastercard", "4444"),
}
_DECLINED = {
    "tok_declined": ("card_declined", "Cardul a fost refuzat de bancă."),
    "tok_insufficient_funds": ("insufficient_funds", "Fonduri insuficiente pe card."),
    "tok_expired_card": ("expired_card", "Cardul a expirat."),
}


class SimulatedProcessor:
    """Procesatorul de test (fără bani reali)."""

    def charge(self, token: str, amount: Decimal) -> Charge:
        if token in _SUCCESS:
            return _SUCCESS[token]
        if token in _DECLINED:
            raise CardDeclinedError(*_DECLINED[token])
        raise CardDeclinedError(
            "invalid_payment_method", "Metoda de plată nu este validă."
        )


def get_processor() -> Processor:
    """Procesatorul folosit acum (simulat)."""
    return SimulatedProcessor()
