"""Preferințele de notificare ale utilizatorului (KAN-52).

Ce poate alege utilizatorul:
- e-mailul: pornit / oprit general și pe fiecare categorie de notificări;
- în aplicație: mereu pornit (centrul de notificări păstrează istoricul);
- push și SMS: indisponibile (nu există dispozitive sau numere de telefon
  salvate), deci rămân oprite; încercarea de a le porni primește 422.

Regula de siguranță: **incidentele urgente nu pot fi oprite**. Categoria
`incident_urgent` păstrează mereu e-mailul în matrice (o cerere care îl scoate
primește 422 `URGENT_CHANNEL_REQUIRED`), iar la trimitere urgențele pleacă pe
e-mail chiar și cu e-mailul oprit general.

Aceleași reguli le aplică `NotificationDeliveryService.enqueue` prin
`email_allowed`, deci preferințele se respectă pentru orice notificare, oricare
ar fi partea aplicației care o creează.
"""

from sqlalchemy.orm import Session

from app.core.exceptions import UnprocessableError
from app.models import NotificationCategory, NotificationPreferences, User
from app.models.enums import ADMIN_ONLY_CATEGORIES
from app.schemas.notification_preferences import (
    CategoryChannelsOut,
    ChannelsOut,
    EmailChannelOut,
    NotificationPreferencesOut,
    NotificationPreferencesUpdate,
    PushChannelOut,
    SmsChannelOut,
)

# Categoria care nu poate rămâne fără e-mail.
URGENT = NotificationCategory.INCIDENT_URGENT
# Canalele pe care utilizatorul nu le poate porni deocamdată.
UNAVAILABLE_CHANNELS = {"push", "sms"}


class NotificationPreferencesService:
    def __init__(self, db: Session) -> None:
        self.db = db
        # Preferințele deja citite, după utilizator (o notificare trimisă multor
        # utilizatori nu citește de două ori același rând).
        self._cache: dict[int, NotificationPreferences | None] = {}

    # ---------- citire ----------
    def get(self, user: User) -> NotificationPreferencesOut:
        """Preferințele utilizatorului, cu valorile implicite completate."""
        return self._present(user, self._row(user.id))

    def email_allowed(self, user_id: int, category: NotificationCategory) -> bool:
        """Dacă o notificare din această categorie poate pleca pe e-mail."""
        if category == URGENT:
            return True  # urgențele nu dispar niciodată
        row = self._row(user_id)
        if row is None:
            return True
        return row.email_enabled and category.value not in row.email_muted_categories

    # ---------- salvare ----------
    def update(
        self, user: User, body: NotificationPreferencesUpdate
    ) -> NotificationPreferencesOut:
        """Salvează schimbările trimise (restul rămân cum erau); face commit."""
        self._validate(body)
        row = self._row(user.id)
        if row is None:
            row = NotificationPreferences(
                user_id=user.id, email_enabled=True, email_muted_categories=[]
            )
            self.db.add(row)
            self._cache[user.id] = row

        if body.channels is not None and body.channels.email is not None:
            row.email_enabled = body.channels.email.enabled
        if body.categories is not None:
            muted = set(row.email_muted_categories or [])
            for item in body.categories:
                if "email" in item.channels:
                    muted.discard(item.category.value)
                else:
                    muted.add(item.category.value)
            # Ordinea din enum, ca rândul să fie stabil (și ușor de citit în DB).
            row.email_muted_categories = [
                c.value for c in NotificationCategory if c.value in muted
            ]
        self.db.commit()
        self.db.refresh(row)
        return self._present(user, row)

    def _validate(self, body: NotificationPreferencesUpdate) -> None:
        """Regulile de mai sus; prima încălcată oprește cererea (422)."""
        if body.channels is not None:
            for name in sorted(UNAVAILABLE_CHANNELS):
                toggle = getattr(body.channels, name)
                if toggle is not None and toggle.enabled:
                    raise _unavailable(name)
        if body.categories is None:
            return
        seen: set[NotificationCategory] = set()
        for item in body.categories:
            if item.category in seen:
                raise UnprocessableError(
                    f"Categoria {item.category.value} apare de mai multe ori.",
                    code="DUPLICATE_CATEGORY",
                )
            seen.add(item.category)
            for channel in item.channels:
                if channel in UNAVAILABLE_CHANNELS:
                    raise _unavailable(channel)
            if "in_app" not in item.channels:
                raise UnprocessableError(
                    "Notificările în aplicație nu pot fi oprite: centrul de "
                    "notificări păstrează istoricul.",
                    code="IN_APP_REQUIRED",
                )
            if item.category == URGENT and "email" not in item.channels:
                raise UnprocessableError(
                    "Incidentele urgente rămân active pe e-mail; nu pot fi oprite.",
                    code="URGENT_CHANNEL_REQUIRED",
                )

    # ---------- comun ----------
    def _row(self, user_id: int) -> NotificationPreferences | None:
        """Rândul utilizatorului (sau None = valorile implicite), citit o dată."""
        if user_id not in self._cache:
            self._cache[user_id] = self.db.get(NotificationPreferences, user_id)
        return self._cache[user_id]

    @staticmethod
    def _present(
        user: User, row: NotificationPreferences | None
    ) -> NotificationPreferencesOut:
        """Răspunsul din contract, pentru rândul dat (sau valorile implicite)."""
        email_enabled = True if row is None else row.email_enabled
        muted = set() if row is None else set(row.email_muted_categories or [])
        categories = [
            CategoryChannelsOut(
                category=category,
                channels=(
                    ["in_app", "email"]
                    if category == URGENT or category.value not in muted
                    else ["in_app"]
                ),
            )
            for category in NotificationCategory
            # Notificările administratorilor (doar în aplicație) nu au canale de ales.
            if category not in ADMIN_ONLY_CATEGORIES
        ]
        return NotificationPreferencesOut(
            channels=ChannelsOut(
                push=PushChannelOut(enabled=False, device_active=False),
                email=EmailChannelOut(enabled=email_enabled, address=user.email),
                sms=SmsChannelOut(enabled=False, number_masked=None, urgent_only=True),
            ),
            categories=categories,
        )


def _unavailable(channel: str) -> UnprocessableError:
    """Eroarea pentru un canal care nu poate fi pornit încă."""
    reason = {
        "push": "nu ai niciun dispozitiv înregistrat pentru notificări push",
        "sms": "nu ai un număr de telefon salvat",
    }[channel]
    return UnprocessableError(
        f"Canalul {channel} nu este disponibil: {reason}.",
        code="CHANNEL_UNAVAILABLE",
        extensions={"channel": channel},
    )
