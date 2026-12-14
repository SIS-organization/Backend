"""Linkul rapid de anulare din reminder: `/bookings/quick-cancel/{token}`.

„Nu mai poți ajunge? Eliberează locul aici.” Reminderul în aplicație are un buton
cu acest link. Token-ul este un JWT cu cheia lui proprie (`QUICK_CANCEL`), legat de
utilizator (`sub`) și de rezervare (`bid`), și expiră la începutul rezervării.
Nu se păstrează nimic în baza de date: anularea se face o singură dată oricum,
pentru că rezervarea anulată nu mai poate fi anulată din nou.

Endpoint-urile cer și autentificarea: un link copiat nu este suficient, iar
token-ul altui utilizator primește 404 (nu dezvăluie că rezervarea există).
"""

from datetime import timedelta

import jwt
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError, NotFoundError
from app.core.security import QUICK_CANCEL, create_quick_cancel_token, decode_token
from app.core.time import now_local, to_api
from app.models import Booking, BookingStatus, User
from app.repositories.booking_repository import BookingRepository
from app.repositories.payment_repository import OPEN_STATUSES, PaymentRepository

# Un JWT obișnuit are ~200 de caractere; limita oprește căile uriașe.
MAX_TOKEN_LENGTH = 1024

_NOT_FOUND = "Linkul de anulare nu este valid."


def quick_cancel_token(booking: Booking) -> str:
    """Token-ul linkului pentru o rezervare (expiră la începutul ei)."""
    return create_quick_cancel_token(
        booking.user_id, booking.id, to_api(booking.start_time)
    )


def quick_cancel_href(booking: Booking) -> str:
    """Calea din API (fără `/v1`) pe care o apelează butonul din reminder."""
    return f"/bookings/quick-cancel/{quick_cancel_token(booking)}"


class QuickCancelService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.bookings = BookingRepository(db)
        self.payments = PaymentRepository(db)

    def resolve(self, user: User, token: str) -> Booking:
        """Rezervarea din token, dacă token-ul este valid și al utilizatorului.

        410 `LINK_EXPIRED`: rezervarea a început (token expirat). 404: token
        alterat, al altui utilizator sau rezervare inexistentă.
        """
        if len(token) > MAX_TOKEN_LENGTH:
            raise NotFoundError(_NOT_FOUND)
        try:
            claims = decode_token(QUICK_CANCEL, token)
        except jwt.ExpiredSignatureError as exc:
            raise AppError(
                "Linkul a expirat: rezervarea a început deja.",
                code="LINK_EXPIRED",
                status_code=410,
                title="Gone",
            ) from exc
        except jwt.InvalidTokenError as exc:
            raise NotFoundError(_NOT_FOUND) from exc

        subject, booking_id = claims.get("sub"), claims.get("bid")
        if subject != str(user.id) or not isinstance(booking_id, int):
            raise NotFoundError(_NOT_FOUND)
        booking = self.bookings.get(booking_id)
        if booking is None or booking.user_id != user.id:
            raise NotFoundError(_NOT_FOUND)
        return booking

    def check(self, booking: Booking) -> str | None:
        """De ce nu se poate anula rezervarea (codul erorii) sau None dacă se poate.

        Aceleași reguli ca `POST /bookings/{id}/cancel`: rezervare activă și cu cel
        puțin `min_cancel_notice_hours` ore înainte (una neplătită, oricând).
        """
        if booking.status != BookingStatus.CONFIRMED:
            return "BOOKING_NOT_CANCELLABLE_IN_STATE"
        payment = self.payments.by_bookings([booking.id]).get(booking.id)
        if payment is not None and payment.status in OPEN_STATUSES:
            return None
        notice = timedelta(hours=get_settings().min_cancel_notice_hours)
        if booking.start_time - now_local() < notice:
            return "CANCELLATION_WINDOW_EXPIRED"
        return None
