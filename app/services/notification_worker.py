"""Procesul din fundal: trimite livrările scadente (KAN-84), anulează
rezervările neplătite la timp (plăți) și pune în coadă reminderele (KAN-49).

Pornește odată cu aplicația (`lifespan` din `main.py`) și, la fiecare
`notification_worker_interval_seconds`, anulează rezervările a căror plată a
expirat, adaugă reminderele rezervărilor care încep curând (anunțurile pleacă în
aceeași rundă), apoi trimite livrările din coadă și pe cele a căror reîncercare a
venit. Fiecare rundă folosește o sesiune proprie și rulează
într-un fir separat, ca să nu blocheze cererile HTTP.

O eroare într-o rundă (ex. baza de date indisponibilă) este scrisă în log, iar
procesul continuă la runda următoare; livrările rămân în coadă, nu se pierd.
"""

import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.services.booking_notices import BookingNotices
from app.services.notification_delivery_service import NotificationDeliveryService
from app.services.payment_flow_service import PaymentFlowService

logger = logging.getLogger(__name__)


def run_once() -> int:
    """O rundă: anulează plățile expirate, adaugă reminderele, apoi trimite
    livrările scadente; întoarce câte livrări a încercat."""
    with SessionLocal() as db:
        PaymentFlowService(db).expire_due()
        BookingNotices(db).send_due_reminders()
        return NotificationDeliveryService(db).process_due()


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
