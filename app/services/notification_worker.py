"""Procesul din fundal care trimite livrările scadente (KAN-84).

Pornește odată cu aplicația (`lifespan` din `main.py`) și, la fiecare
`notification_worker_interval_seconds`, trimite livrările din coadă și pe cele a
căror reîncercare a venit. Fiecare rundă folosește o sesiune proprie și rulează
într-un fir separat, ca să nu blocheze cererile HTTP.

O eroare într-o rundă (ex. baza de date indisponibilă) este scrisă în log, iar
procesul continuă la runda următoare; livrările rămân în coadă, nu se pierd.
"""

import asyncio
import logging

from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.services.notification_delivery_service import NotificationDeliveryService

logger = logging.getLogger(__name__)


def run_once() -> int:
    """O rundă: trimite livrările scadente; întoarce câte a încercat."""
    with SessionLocal() as db:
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
