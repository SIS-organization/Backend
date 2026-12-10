"""Scheme pentru administrarea facilităților (KAN-82; Swagger: `FacilityWrite`).

Răspunsul este `FacilityOut` (schema `Facility` din Swagger), din `facility.py`.
"""

import unicodedata
from datetime import time
from decimal import Decimal
from typing import Annotated

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    UrlConstraints,
    field_validator,
    model_validator,
)

from app.schemas.common import CamelModel
from app.services.facility_catalog import AmenityCode, SportCode

# Facilitățile noi fără campus primesc aceeași valoare ca cele din seed.
DEFAULT_CAMPUS = "Campus USV"

# Cel mai mare număr de rezervări simultane acceptat (ex. culoarele unui bazin).
MAX_CAPACITY = 50

# Ora din Swagger: „HH:MM”, 00:00–23:59.
_CLOCK = r"^([01]\d|2[0-3]):[0-5]\d$"


def _no_control_chars(value: str, allow_newlines: bool = False) -> str:
    """Refuză caracterele de control (ex. \\x00, \\x1b), care nu au ce căuta într-un
    nume afișat și pot strica exporturile sau jurnalul. Descrierea poate avea
    rânduri noi și tab-uri."""
    allowed = {"\n", "\r", "\t"} if allow_newlines else set()
    if any(unicodedata.category(c) == "Cc" and c not in allowed for c in value):
        raise ValueError("Textul conține caractere de control nepermise.")
    return value


def _single_line(value: str) -> str:
    """Un singur rând, cu spațiile multiple strânse („Sală  de sport” → „Sală de
    sport”), ca două nume să nu difere doar prin spații."""
    return " ".join(_no_control_chars(value).split())


def _multiline(value: str) -> str:
    """Text pe mai multe rânduri (descrierea), fără caractere de control."""
    return _no_control_chars(value, allow_newlines=True)


Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=100),
    AfterValidator(_single_line),
]
Description = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=500),
    AfterValidator(_multiline),
]
Campus = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=150),
    AfterValidator(_single_line),
]
# Doar adrese web (http / https): fără `javascript:`, `data:` sau `file:`.
ImageUrl = Annotated[
    HttpUrl, UrlConstraints(max_length=500, allowed_schemes=["http", "https"])
]
Clock = Annotated[str, StringConstraints(pattern=_CLOCK)]
# Un preț în lei: 0–10 000, cu cel mult 2 zecimale (ex. 15 sau 15.50).
Price = Annotated[Decimal, Field(ge=0, le=10_000, decimal_places=2)]


class FacilityWrite(CamelModel):
    """Corpul pentru POST /admin/facilities și PUT /admin/facilities/{id}.

    `PUT` înlocuiește toate câmpurile din Swagger: unul opțional lipsă se golește
    (`description`, `imageUrl`, `amenities`) sau primește valoarea implicită
    (`campus`). `capacity` (extensie, nu e în Swagger) rămâne neschimbat la `PUT`
    dacă lipsește; la creare este 1. Câmpurile necunoscute sunt refuzate (400),
    ca nimeni să nu poată trimite, de exemplu, `isActive` sau `id`.
    """

    model_config = ConfigDict(extra="forbid")

    name: Name
    description: Description | None = None
    campus: Campus | None = None
    image_url: ImageUrl | None = None
    sports: list[SportCode] = Field(min_length=1, max_length=len(SportCode))
    amenities: list[AmenityCode] = Field(
        default_factory=list, max_length=len(AmenityCode)
    )
    opening_time: Clock
    closing_time: Clock
    # Prețurile unui interval de 60 de minute (lei): întreg și redus (primele 4
    # rezervări ale lunii pentru studenți și cadre didactice). Redus ≤ întreg,
    # altfel 400 `INVALID_PRICING` (verificat în serviciu, ca să aibă codul lui).
    full_price: Price
    reduced_price: Price
    # Extensie: câte rezervări simultane acceptă facilitatea (ex. 4 culoare).
    capacity: int | None = Field(default=None, ge=1, le=MAX_CAPACITY)

    @field_validator("sports", "amenities")
    @classmethod
    def _without_duplicates(cls, values: list) -> list:
        """Un cod trimis de două ori contează o dată (ordinea primei apariții)."""
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def _valid_hours(self) -> "FacilityWrite":
        """Programul începe și se termină la ore fixe (intervalele de rezervare
        încep la ore fixe), iar închiderea este după deschidere."""
        opening, closing = self.opening, self.closing
        if opening.minute != 0 or closing.minute != 0:
            raise ValueError(
                "Programul trebuie să înceapă și să se termine la ore fixe "
                "(ex. 08:00–21:00)."
            )
        if closing <= opening:
            raise ValueError("Ora de închidere trebuie să fie după ora de deschidere.")
        return self

    @property
    def opening(self) -> time:
        """Ora de deschidere ca `time`."""
        return time.fromisoformat(self.opening_time)

    @property
    def closing(self) -> time:
        """Ora de închidere ca `time`."""
        return time.fromisoformat(self.closing_time)

    @property
    def image(self) -> str | None:
        """Adresa imaginii ca text (sau `None`)."""
        return str(self.image_url) if self.image_url is not None else None
