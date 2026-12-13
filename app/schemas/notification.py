"""Schemele pentru centrul de notificări al utilizatorului (KAN-50)."""

import enum
from datetime import datetime
from typing import Literal

from pydantic import ConfigDict, field_serializer

from app.core.time import to_api
from app.models.enums import NotificationCategory
from app.schemas.common import CamelModel, PageMeta


class NotificationTab(str, enum.Enum):
    """Taburile din interfață: „Toate / Necitite / Rezervări / Lista de așteptare /
    Campus și incidente” (scurtături peste filtrele `read` și `category`)."""

    ALL = "all"
    UNREAD = "unread"
    BOOKINGS = "bookings"
    WAITLIST = "waitlist"
    CAMPUS_INCIDENTS = "campus_incidents"


# Categoriile fiecărui tab (tabul „unread” filtrează după stare, nu după categorie).
TAB_CATEGORIES: dict[NotificationTab, frozenset[NotificationCategory]] = {
    NotificationTab.BOOKINGS: frozenset(
        {
            NotificationCategory.BOOKING_CONFIRMATION,
            NotificationCategory.REMINDER,
            NotificationCategory.CANCELLATION,
            NotificationCategory.PAYMENT_RECEIPT,
            NotificationCategory.PAYMENT_REFUND,
            NotificationCategory.PAYMENT_EXPIRED,
        }
    ),
    NotificationTab.WAITLIST: frozenset({NotificationCategory.WAITLIST_OFFER}),
    NotificationTab.CAMPUS_INCIDENTS: frozenset(
        {
            NotificationCategory.UNIVERSITY_ACTIVITY,
            NotificationCategory.MAINTENANCE,
            NotificationCategory.INCIDENT_URGENT,
            NotificationCategory.REOPENING,
            NotificationCategory.REPORT_UPDATE,  # KAN-109: sesizările
        }
    ),
}


class TimeSlotOut(CamelModel):
    """Un interval orar (ora cu offset, ca în restul API-ului)."""

    start_time: datetime
    end_time: datetime

    @field_serializer("start_time", "end_time")
    def _with_offset(self, value: datetime) -> str:
        return to_api(value).isoformat()


class NotificationRelated(CamelModel):
    """Obiectele la care se referă notificarea (pentru linkuri în interfață)."""

    booking_id: int | None = None
    facility_id: int | None = None
    waitlist_entry_id: int | None = None
    incident_id: int | None = None


class NotificationAction(CamelModel):
    """Acțiunea afișată în card. `href` este calea din API (fără `/v1`) pe care
    o apelează butonul: POST pentru ofertă, GET pentru rezervare."""

    type: Literal[
        "accept_waitlist_offer",
        "decline_waitlist_offer",
        "quick_cancel",
        "open_booking",
        # Doar la notificările administratorilor: `href` este pagina din zona de
        # administrare a frontendului (ex. /admin/sesizari), nu o cale din API.
        "open_admin_page",
    ]
    label: str
    href: str


class NotificationOffer(CamelModel):
    """Oferta din lista de așteptare, cât timp mai poate fi acceptată."""

    # Rezervarea actuală a utilizatorului, când oferta este o mutare.
    current: TimeSlotOut | None = None
    # Intervalul eliberat, oferit utilizatorului.
    alternative: TimeSlotOut
    # True = acceptarea MUTĂ rezervarea actuală (nu adaugă una în plus).
    replaces_not_adds: bool
    offer_expires_at: datetime | None = None

    @field_serializer("offer_expires_at")
    def _expires_with_offset(self, value: datetime | None) -> str | None:
        return to_api(value).isoformat() if value else None


class NotificationOut(CamelModel):
    """O notificare din centrul de notificări."""

    id: int
    category: NotificationCategory
    # `urgent` doar pentru incidentele urgente (afișate evidențiat).
    priority: Literal["normal", "urgent"]
    title: str
    body: str
    read: bool
    read_at: datetime | None = None
    created_at: datetime
    # Canalele pe care a ajuns: mereu `in_app`, plus cele externe trimise cu succes.
    delivered_via: list[str]
    related: NotificationRelated
    action: NotificationAction | None = None
    offer: NotificationOffer | None = None

    @field_serializer("created_at", "read_at")
    def _with_offset(self, value: datetime | None) -> str | None:
        return to_api(value).isoformat() if value else None


class NotificationPage(PageMeta):
    """O pagină din centrul de notificări, cu numărul total de necitite (insigna)."""

    unread_count: int
    items: list[NotificationOut]


class UnreadCountOut(CamelModel):
    """Numărul de notificări necitite, pentru insigna din meniu."""

    unread_count: int


class NotificationUpdate(CamelModel):
    """Corpul `PATCH /notifications/{id}`: citită (true) sau necitită (false)."""

    model_config = ConfigDict(extra="forbid")

    read: bool
