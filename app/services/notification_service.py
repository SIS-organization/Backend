"""Centrul de notificări al utilizatorului (KAN-50): lista, numărul de necitite
și marcarea ca citite / necitite.

Notificările sunt create de restul aplicației (rezervări, lista de așteptare,
incidente, plăți); aici doar le citim și le schimbăm starea de citire. Un
utilizator vede doar notificările lui: o notificare a altcuiva primește același
404 ca una inexistentă, ca nimeni să nu poată afla ce id-uri există.
"""

import math
from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.core.time import now_local
from app.models import (
    Booking,
    BookingStatus,
    Incident,
    Notification,
    NotificationCategory,
    User,
    WaitlistEntry,
    WaitlistStatus,
)
from app.repositories.notification_repository import NotificationRepository
from app.schemas.notification import (
    TAB_CATEGORIES,
    NotificationAction,
    NotificationOffer,
    NotificationOut,
    NotificationPage,
    NotificationRelated,
    NotificationTab,
    TimeSlotOut,
)
from app.services.admin_notifications import ADMIN_LINKS
from app.services.quick_cancel_service import quick_cancel_href


class NotificationService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = NotificationRepository(db)

    # ---------- citire ----------
    def list_page(
        self,
        user: User,
        tab: NotificationTab = NotificationTab.ALL,
        read: bool | None = None,
        category: NotificationCategory | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> NotificationPage:
        """O pagină din centrul de notificări.

        Tabul, `read` și `category` se combină (toate trebuie îndeplinite); o
        combinație imposibilă (ex. tabul „Necitite” cu `read=true`, sau tabul
        „Rezervări” cu categoria `maintenance`) întoarce o listă goală.
        """
        categories = TAB_CATEGORIES.get(tab)
        if category is not None:
            categories = (
                {category} if categories is None or category in categories else set()
            )
        if tab is NotificationTab.UNREAD:
            # „Necitite” înseamnă read=false; read=true în plus nu poate da nimic.
            categories, read = (set(), read) if read is True else (categories, False)

        items, total = self.repo.list_for_user(
            user.id, categories, read, page, page_size
        )
        return NotificationPage(
            items=self.present_many(items),
            unread_count=self.repo.unread_count(user.id),
            page=page,
            page_size=page_size,
            total_items=total,
            total_pages=math.ceil(total / page_size),
        )

    def unread_count(self, user: User) -> int:
        """Numărul de necitite, pentru insigna din meniu."""
        return self.repo.unread_count(user.id)

    def get(self, user: User, notification_id: int) -> NotificationOut:
        """O notificare a utilizatorului (nu o marchează ca citită)."""
        return self.present_many([self._own(user, notification_id)])[0]

    # ---------- marcarea ca citite ----------
    def set_read(self, user: User, notification_id: int, read: bool) -> NotificationOut:
        """Citită (true) sau necitită (false). O notificare deja citită își
        păstrează momentul primei citiri."""
        notification = self._own(user, notification_id, lock=True)
        if read and notification.read_at is None:
            notification.read_at = now_local()
        elif not read:
            notification.read_at = None
        self.db.commit()
        self.db.refresh(notification)
        return self.present_many([notification])[0]

    def read_all(self, user: User) -> int:
        """Marchează toate necititele ca citite; întoarce câte au fost."""
        marked = self.repo.mark_all_read(user.id, now_local())
        self.db.commit()
        return marked

    def _own(
        self, user: User, notification_id: int, lock: bool = False
    ) -> Notification:
        """Notificarea utilizatorului sau 404 (și pentru notificările altora)."""
        notification = self.repo.get_for_user(user.id, notification_id, lock=lock)
        if notification is None:
            raise NotFoundError(
                f"Notificarea {notification_id} nu există.",
                code="NOTIFICATION_NOT_FOUND",
            )
        return notification

    # ---------- prezentarea ----------
    def present_many(
        self, notifications: Sequence[Notification]
    ) -> list[NotificationOut]:
        """Notificările pentru răspuns. Rezervările, ofertele, incidentele și
        livrările legate se încarcă o singură dată pentru toată pagina."""
        bookings = self._by_id(Booking, (n.booking_id for n in notifications))
        entries = self._by_id(
            WaitlistEntry, (n.waitlist_entry_id for n in notifications)
        )
        incidents = self._by_id(Incident, (n.incident_id for n in notifications))
        channels = self.repo.delivered_channels(n.id for n in notifications)
        now = now_local()

        result = []
        for n in notifications:
            booking = bookings.get(n.booking_id)
            entry = entries.get(n.waitlist_entry_id)
            incident = incidents.get(n.incident_id)
            facility_id = next(
                (o.facility_id for o in (booking, entry, incident) if o is not None),
                None,
            )
            offer = _open_offer(entry, booking, now)
            result.append(
                NotificationOut(
                    id=n.id,
                    category=n.category,
                    priority=(
                        "urgent"
                        if n.category == NotificationCategory.INCIDENT_URGENT
                        else "normal"
                    ),
                    title=n.title,
                    body=n.body,
                    read=n.read_at is not None,
                    read_at=n.read_at,
                    created_at=n.created_at,
                    delivered_via=["in_app", *sorted(channels.get(n.id, ()))],
                    related=NotificationRelated(
                        booking_id=n.booking_id,
                        facility_id=facility_id,
                        waitlist_entry_id=n.waitlist_entry_id,
                        incident_id=n.incident_id,
                    ),
                    action=_action(n, entry, booking, offer, now),
                    offer=offer,
                )
            )
        return result

    def _by_id(self, model, ids) -> dict:
        """Rândurile modelului cu id-urile date (fără None), după id."""
        wanted = {i for i in ids if i is not None}
        if not wanted:
            return {}
        return {
            row.id: row
            for row in self.db.scalars(select(model).where(model.id.in_(wanted)))
        }


def _open_offer(
    entry: WaitlistEntry | None, booking: Booking | None, now
) -> NotificationOffer | None:
    """Oferta din lista de așteptare, doar cât timp mai poate fi acceptată
    (status `offered`, neexpirată, interval încă în viitor)."""
    if entry is None or entry.status != WaitlistStatus.OFFERED:
        return None
    if entry.offer_expires_at is not None and entry.offer_expires_at <= now:
        return None
    if entry.start_time <= now:
        return None
    current = None
    if entry.replace_booking_id is not None and booking is not None:
        current = TimeSlotOut(start_time=booking.start_time, end_time=booking.end_time)
    return NotificationOffer(
        current=current,
        alternative=TimeSlotOut(start_time=entry.start_time, end_time=entry.end_time),
        replaces_not_adds=entry.replace_booking_id is not None,
        offer_expires_at=entry.offer_expires_at,
    )


def _action(
    notification: Notification,
    entry: WaitlistEntry | None,
    booking: Booking | None,
    offer: NotificationOffer | None,
    now,
) -> NotificationAction | None:
    """Butonul din card: acceptarea ofertei încă deschise, anularea rapidă din
    reminder, deschiderea unei rezervări care încă nu s-a încheiat sau, la
    notificările administratorilor, pagina din administrare; altfel niciun buton."""
    link = ADMIN_LINKS.get(notification.category)
    if link is not None:
        label, href = link
        return NotificationAction(type="open_admin_page", label=label, href=href)
    if offer is not None and entry is not None:
        hour = f"{entry.start_time:%H:%M}"
        return NotificationAction(
            type="accept_waitlist_offer",
            label=(
                f"Solicită mutarea la {hour}"
                if offer.replaces_not_adds
                else f"Rezervă intervalul de la {hour}"
            ),
            href=f"/waitlist/{entry.id}/accept",
        )
    # Reminderul: „Nu mai poți ajunge? Eliberează locul” – linkul rapid de anulare,
    # cât timp rezervarea se mai poate anula (cu cel puțin N ore înainte).
    if (
        booking is not None
        and notification.category == NotificationCategory.REMINDER
        and booking.status == BookingStatus.CONFIRMED
        and booking.start_time - now
        >= timedelta(hours=get_settings().min_cancel_notice_hours)
    ):
        return NotificationAction(
            type="quick_cancel",
            label="Nu mai poți ajunge? Eliberează locul",
            href=quick_cancel_href(booking),
        )
    if (
        booking is not None
        and notification.category != NotificationCategory.WAITLIST_OFFER
        and booking.status == BookingStatus.CONFIRMED
        and booking.end_time > now
    ):
        return NotificationAction(
            type="open_booking", label="Vezi rezervarea", href=f"/bookings/{booking.id}"
        )
    return None
