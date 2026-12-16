"""Token-uri JWT și chei derivate.

Toate token-urile se semnează cu HS256, dar fiecare TIP de token are propria
cheie, derivată din `JWT_SECRET` (HMAC). Astfel un token de un tip (de exemplu
`state`-ul SSO sau codul simulat) nu poate fi folosit niciodată ca alt tip
(de exemplu ca token de acces), chiar dacă are o semnătură „validă".

Claim-urile token-ului de acces respectă Swagger-ul: `sub` (id-ul utilizatorului),
`role` și `exp`. În plus: `iat`, `token_use` (tipul token-ului) și `sid` (sesiunea
din `auth_sessions`; după `/auth/logout` token-ul nu mai este acceptat).

Token-ul de reînnoire NU este un JWT: este un șir aleator opac, păstrat în baza de
date doar ca amprentă (vezi `app/services/session_service.py`).
"""

import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt

from app.core.config import get_settings
from app.models.enums import UserRole

ALGORITHM = "HS256"

ACCESS = "access"
SSO_STATE = "sso_state"
SSO_CODE = "sso_code"
PKCE = "pkce"
# Linkul de anulare rapidă din reminder (`/bookings/quick-cancel/{token}`).
QUICK_CANCEL = "quick_cancel"
EMAIL_VERIFICATION = "email_verification"


def derive_key(purpose: str) -> bytes:
    """Cheie de 32 de octeți, specifică unui scop, derivată din JWT_SECRET."""
    secret = get_settings().jwt_secret.encode()
    return hmac.new(secret, f"usv-sport:{purpose}".encode(), hashlib.sha256).digest()


def encode_token(
    purpose: str,
    claims: dict[str, Any],
    ttl: timedelta,
    *,
    expires_at: datetime | None = None,
) -> str:
    """Semnează un token de tipul `purpose`, valabil `ttl` (sau până la
    `expires_at`, un moment cu fus orar, când este dat)."""
    now = datetime.now(timezone.utc)
    exp = expires_at if expires_at is not None else now + ttl
    payload = {**claims, "token_use": purpose, "iat": now, "exp": exp}
    return jwt.encode(payload, derive_key(purpose), algorithm=ALGORITHM)


def decode_token(purpose: str, token: str) -> dict[str, Any]:
    """Verifică semnătura, expirarea și tipul. Ridică `jwt.InvalidTokenError`."""
    payload = jwt.decode(
        token,
        derive_key(purpose),
        algorithms=[ALGORITHM],  # niciodată „none" sau alt algoritm
        options={"require": ["exp", "iat", "token_use"]},
    )
    if payload["token_use"] != purpose:
        raise jwt.InvalidTokenError("Tipul token-ului nu este cel așteptat.")
    return payload


def access_token_ttl() -> timedelta:
    return timedelta(minutes=get_settings().jwt_access_ttl_minutes)


def create_access_token(
    user_id: int, role: UserRole, session_id: int | None = None
) -> str:
    """JWT de acces: `sub`, `role`, `exp` (Swagger) + `iat`, `token_use` și,
    pentru token-urile emise la autentificare / reînnoire, `sid` (sesiunea)."""
    claims: dict[str, Any] = {"sub": str(user_id), "role": role.value}
    if session_id is not None:
        claims["sid"] = session_id
    return encode_token(ACCESS, claims, access_token_ttl())


def decode_access_token(token: str) -> dict[str, Any]:
    """Token de acces valid sau `jwt.InvalidTokenError` (expirat, alterat etc.)."""
    return decode_token(ACCESS, token)


def create_quick_cancel_token(
    user_id: int, booking_id: int, expires_at: datetime
) -> str:
    """Token-ul linkului de anulare rapidă: legat de utilizator și de rezervare,
    expiră la începutul rezervării (`expires_at`, cu fus orar)."""
    return encode_token(
        QUICK_CANCEL,
        {"sub": str(user_id), "bid": booking_id},
        timedelta(0),
        expires_at=expires_at,
    )
