"""Modelul (tabela) `facilities`."""

from datetime import time
from decimal import Decimal

from sqlalchemy import Numeric, String, Text, Time, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.enums import FacilityType, pg_enum
from app.models.mixins import TimestampMixin


class Facility(TimestampMixin, Base):
    """O facilitate sportivă (teren, sală fitness, bazin, sală de sport).

    KAN-82: descrierea, imaginea, sporturile, dotările și programul sunt ale
    fiecărei facilități (le editează administratorul). `is_active = False`
    înseamnă dezactivată: nu se mai rezervă, dar rândul și istoricul rămân.
    Listele `sports` / `amenities` se înlocuiesc întregi (nu se modifică pe loc),
    ca SQLAlchemy să observe schimbarea.
    """

    __tablename__ = "facilities"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    type: Mapped[FacilityType] = mapped_column(pg_enum(FacilityType, "facility_type"))
    # Câte rezervări simultane suportă (ex. 4 culoare la bazin).
    capacity: Mapped[int] = mapped_column(server_default=text("1"))
    location: Mapped[str] = mapped_column(String(150))
    description: Mapped[str | None] = mapped_column(String(500))
    image_url: Mapped[str | None] = mapped_column(String(500))
    # Coduri din `facility_catalog` (SportCode / AmenityCode), în ordinea aleasă.
    sports: Mapped[list[str]] = mapped_column(ARRAY(Text))
    amenities: Mapped[list[str]] = mapped_column(
        ARRAY(Text), server_default=text("'{}'")
    )
    # Programul zilnic (ora locală); intervalele de rezervare sunt între ele.
    opening_time: Mapped[time] = mapped_column(Time, server_default=text("'08:00'"))
    closing_time: Mapped[time] = mapped_column(Time, server_default=text("'21:00'"))
    # Prețurile unui interval de 60 de minute, în lei: întreg și redus (primele 4
    # rezervări ale lunii pentru studenți și cadre didactice).
    full_price: Mapped[Decimal] = mapped_column(Numeric(8, 2), server_default=text("0"))
    reduced_price: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), server_default=text("0")
    )
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
