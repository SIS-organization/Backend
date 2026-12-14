"""Acces la tabela `facilities`."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Facility

# Cheia blocării PostgreSQL care serializează crearea / redenumirea facilităților
# (KAN-82), ca două cereri simultane să nu poată folosi același nume.
CATALOG_LOCK_KEY = 820082


class FacilityRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_all(self) -> list[Facility]:
        """Toate facilitățile (și cele dezactivate), în ordinea id-ului."""
        return list(self.db.scalars(select(Facility).order_by(Facility.id)))

    def get(self, facility_id: int) -> Facility | None:
        """Facilitatea cu acest id (sau `None`)."""
        return self.db.get(Facility, facility_id)

    def get_for_update(self, facility_id: int) -> Facility | None:
        """Citește facilitatea și o blochează până la commit.

        Cererile simultane pentru aceeași facilitate așteaptă una după alta,
        deci două persoane nu pot lua ultimul loc liber în același timp.
        """
        return self.db.scalar(
            select(Facility).where(Facility.id == facility_id).with_for_update()
        )

    def add(self, facility: Facility) -> Facility:
        """Adaugă facilitatea (id-ul se completează imediat, fără commit)."""
        self.db.add(facility)
        self.db.flush()
        return facility

    def lock_catalog(self) -> None:
        """Blocare până la sfârșitul tranzacției pentru crearea / redenumirea
        facilităților: verificarea „numele e liber” și salvarea nu pot fi
        intercalate cu ale altei cereri."""
        self.db.execute(select(func.pg_advisory_xact_lock(CATALOG_LOCK_KEY)))
