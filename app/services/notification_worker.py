"""Procesul din fundal: trimite livrările scadente (KAN-84), anulează
rezervările neplătite la timp (plăți), pune în coadă reminderele (KAN-49),
trimite raportul lunar administratorilor (KAN-113) și șterge sesiunile de
autentificare vechi.

Pornește odată cu aplicația (`lifespan` din `main.py`) și, la fiecare
`notification_worker_interval_seconds`, anulează rezervările a căror plată a
expirat, adaugă reminderele rezervărilor care încep curând (anunțurile pleacă în
aceeași rundă), apoi trimite livrările din coadă și pe cele a căror reîncercare a
venit. Fiecare rundă folosește o sesiune proprie și rulează
într-un fir separat, ca să nu blocheze cererile HTTP.

Pașii sunt independenți: o eroare într-unul (ex. la anularea plăților)
este scrisă în log, iar ceilalți rulează mai departe în aceeași rundă, ca
reminderele (KAN-51) și livrările să plece la timp. O eroare a întregii runde
(ex. baza de date indisponibilă) este scrisă în log, iar procesul continuă la
runda următoare; livrările și reminderele rămân de făcut, nu se pierd.
"""

import asyncio
import logging
from collections.abc import Callable

from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.services.booking_notices import BookingNotices
from app.services.monthly_report_service import MonthlyReportService
from app.services.notification_delivery_service import NotificationDeliveryService
from app.services.payment_flow_service import PaymentFlowService
from app.services.session_service import SessionService

logger = logging.getLogger(__name__)


def run_once() -> int:
    """O rundă: anulează plățile expirate, adaugă reminderele, apoi trimite
    livrările scadente; întoarce câte livrări a încercat."""
    with SessionLocal() as db:
        _step(db, "anularea plăților expirate", PaymentFlowService(db).expire_due)
        _step(db, "reminderele", BookingNotices(db).send_due_reminders)
        # KAN-113: raportul lunar, în prima zi a lunii, către toți administratorii.
        _step(db, "raportul lunar", MonthlyReportService(db).send_due)
        # Sesiunile de autentificare încheiate / expirate de mult se șterg.
        _step(db, "curățarea sesiunilor", SessionService(db).delete_old)
        attempted = _step(
            db, "livrarea notificărilor", NotificationDeliveryService(db).process_due
        )
        return attempted or 0


def _step(db: Session, name: str, action: Callable[[], int | None]) -> int | None:
    """Un pas al rundei; la eroare: rollback, log și trecerea la pasul următor."""
    try:
        return action()
    except Exception:  # noqa: BLE001 – pașii următori rulează oricum
        db.rollback()
        logger.exception("Pasul „%s” a eșuat în această rundă.", name)
        return None


async def run_forever() -> None:
    """Rundele, una după alta, până la oprirea aplicației (anularea task-ului)."""
    interval = get_settings().notification_worker_interval_seconds
    while True:
        try:
            await run_in_threadpool(run_once)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 – runda următoare reîncearcă
            logger.exception("Livrarea notificărilor a eșuat în această rundă.")
        await asyncio.sleep(interval)
