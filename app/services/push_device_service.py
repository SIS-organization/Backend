"""Dispozitivele pentru notificări push (`/users/me/push-devices`).

Aici se face doar înregistrarea: trimiterea efectivă are nevoie de un serviciu de
push (FCM / Web Push) și de cheile lui, care nu există încă în proiect. Tabela
păstrează tot ce trebuie pentru ea (token-ul și platforma).

Același dispozitiv înregistrat din nou (același token) nu creează un rând nou:
se actualizează rândul existent, iar dacă era al altui cont (alt utilizator s-a
autentificat pe același telefon) trece la contul curent, ca notificările unui
cont să nu ajungă pe telefonul altcuiva.
"""

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.core.time import now_local
from app.models import PushDevice, User
from app.schemas.push_device import PushDeviceIn

# Câte dispozitive poate avea un utilizator; la depășire se șterge cel mai vechi
# (după ultima înregistrare).
MAX_DEVICES_PER_USER = 20


def _hash(token: str) -> str:
    """Amprenta SHA-256 (hex) a token-ului (cheia de unicitate)."""
    return hashlib.sha256(token.encode()).hexdigest()


class PushDeviceService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def register(self, user: User, body: PushDeviceIn) -> PushDevice:
        """Înregistrează (sau reîmprospătează) dispozitivul; face commit."""
        now = now_local()
        digest = _hash(body.token)
        device = self.db.scalar(
            select(PushDevice).where(PushDevice.token_hash == digest).with_for_update()
        )
        if device is None:
            device = PushDevice(
                user_id=user.id,
                token=body.token,
                token_hash=digest,
                platform=body.platform.value,
                last_seen_at=now,
            )
            self.db.add(device)
        else:
            device.user_id = user.id
            device.platform = body.platform.value
            device.last_seen_at = now
        self.db.flush()
        self._enforce_limit(user.id, keep_id=device.id)
        self.db.commit()
        self.db.refresh(device)
        return device

    def remove(self, user: User, device_id: int) -> None:
        """Șterge un dispozitiv al utilizatorului; 404 dacă nu există sau este al
        altcuiva (nu dezvăluim dispozitivele altor conturi). Face commit."""
        device = self.db.get(PushDevice, device_id)
        if device is None or device.user_id != user.id:
            raise NotFoundError("Dispozitivul nu există.")
        self.db.delete(device)
        self.db.commit()

    def _enforce_limit(self, user_id: int, *, keep_id: int) -> None:
        """Peste `MAX_DEVICES_PER_USER`: șterge dispozitivele cele mai vechi."""
        others = list(
            self.db.scalars(
                select(PushDevice)
                .where(PushDevice.user_id == user_id, PushDevice.id != keep_id)
                .order_by(PushDevice.last_seen_at.desc(), PushDevice.id.desc())
            )
        )
        for old in others[MAX_DEVICES_PER_USER - 1 :]:
            self.db.delete(old)
