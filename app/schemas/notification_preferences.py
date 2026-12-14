"""Schemele pentru preferințele de notificare ale utilizatorului (KAN-52).

Forma urmează Swagger-ul (NotificationPreferences / NotificationPreferencesUpdate):
comutatoarele pe canale și matricea „Categorie × Canal” din ecranul de notificări.
"""

from pydantic import ConfigDict, Field

from app.models.enums import NotificationCategory
from app.schemas.common import CamelModel
from app.schemas.incident import Channel


class PushChannelOut(CamelModel):
    """Notificările push. Aplicația nu are încă dispozitive înregistrate, deci
    canalul este mereu oprit și `deviceActive` este `false`."""

    enabled: bool
    device_active: bool


class EmailChannelOut(CamelModel):
    """E-mailul: comutatorul general și adresa la care pleacă mesajele."""

    enabled: bool
    address: str


class SmsChannelOut(CamelModel):
    """SMS-ul. Utilizatorii nu au număr de telefon salvat, deci canalul este mereu
    oprit, fără număr; când va exista, va fi doar pentru urgențe (`urgentOnly`)."""

    enabled: bool
    number_masked: str | None
    urgent_only: bool


class ChannelsOut(CamelModel):
    push: PushChannelOut
    email: EmailChannelOut
    sms: SmsChannelOut


class CategoryChannelsOut(CamelModel):
    """Un rând din matrice: canalele pe care vine o categorie de notificări."""

    category: NotificationCategory
    channels: list[Channel]


class NotificationPreferencesOut(CamelModel):
    """Preferințele utilizatorului, cu valorile implicite completate."""

    channels: ChannelsOut
    categories: list[CategoryChannelsOut]


class ChannelToggle(CamelModel):
    """Pornirea / oprirea unui canal."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool


class ChannelsUpdate(CamelModel):
    """Comutatoarele trimise; cele lipsă rămân neschimbate."""

    model_config = ConfigDict(extra="forbid")

    push: ChannelToggle | None = None
    email: ChannelToggle | None = None
    sms: ChannelToggle | None = None


class CategoryChannelsUpdate(CamelModel):
    """Canalele unei categorii (lista completă pentru acea categorie)."""

    model_config = ConfigDict(extra="forbid")

    category: NotificationCategory
    channels: list[Channel] = Field(max_length=4)


class NotificationPreferencesUpdate(CamelModel):
    """Corpul `PUT /users/me/notification-preferences`. Ambele părți sunt
    opționale; categoriile netrimise rămân neschimbate."""

    model_config = ConfigDict(extra="forbid")

    channels: ChannelsUpdate | None = None
    categories: list[CategoryChannelsUpdate] | None = Field(default=None, max_length=50)
