"""Sesiunile de autentificare: emiterea token-urilor, reînnoirea și deconectarea.

O sesiune (`auth_sessions`) începe la autentificarea SSO. Răspunsul conține:

- token-ul de acces (JWT, `jwt_access_ttl_minutes`), cu `sid` = id-ul sesiunii;
- token-ul de reînnoire: un șir aleator opac (256 de biți), valabil
  `jwt_refresh_ttl_days`. În baza de date se păstrează doar amprenta lui SHA-256,
  deci o copie a bazei de date nu permite folosirea sesiunilor.

`POST /auth/refresh` ROTEȘTE token-ul de reînnoire: cel primit nu mai este valabil,
iar clientul îl primește pe cel nou. Dacă cineva prezintă din nou un token deja
rotit, înseamnă că acesta a fost copiat (fie de un atacator, fie de clientul legitim
după ce atacatorul l-a folosit deja), deci sesiunea se încheie pentru amândoi
(`REFRESH_TOKEN_REUSED`).

`POST /auth/logout` încheie sesiunea; token-urile de acces cu acest `sid` nu mai
sunt acceptate (`get_current_user`), chiar dacă nu au expirat încă.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import access_token_ttl, create_access_token
from app.core.time import now_local
from app.models import AccessStatus, AuthSession, User
from app.schemas.auth import AuthTokens
from app.services.user_service import UserService

# Câte sesiuni active (dispozitive) poate avea un utilizator; la depășire se
# încheie cea mai veche, ca tabela să nu crească la nesfârșit.
MAX_ACTIVE_SESSIONS = 10
# Sesiunile încheiate sau expirate se păstrează atât, apoi le șterge procesul din
# fundal (ca refolosirea unui token vechi să fie recunoscută o vreme).
RETENTION_DAYS = 30

# Motivele încheierii (coloana `revoked_reason`).
REASON_LOGOUT = "logout"
REASON_REUSE = "reuse"
REASON_SUSPENDED = "suspended"
REASON_LIMIT = "limit"

_INVALID = "Sesiunea a expirat. Autentifică-te din nou."


def hash_token(token: str) -> str:
    """Amprenta SHA-256 (hex) a unui token de reînnoire."""
    return hashlib.sha256(token.encode()).hexdigest()


def _new_refresh_token() -> str:
    """Un token de reînnoire nou: 32 de octeți aleatori, codați URL-safe."""
    return secrets.token_urlsafe(32)


class SessionService:
    """Operațiile pe `auth_sessions`. Metodele publice fac commit."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.settings = get_settings()

    # ---------- autentificarea ----------
    def start(self, user: User, redirect_to: str | None = None) -> AuthTokens:
        """Sesiune nouă pentru un utilizator abia autentificat; face commit."""
        now = now_local()
        token = _new_refresh_token()
        session = AuthSession(
            user_id=user.id,
            refresh_token_hash=hash_token(token),
            expires_at=now + self._refresh_ttl(),
            last_used_at=now,
        )
        self.db.add(session)
        self.db.flush()
        self._enforce_limit(user.id, keep_id=session.id, now=now)
        self.db.commit()
        return self._tokens(user, session, token, redirect_to)

    # ---------- POST /auth/refresh ----------
    def refresh(self, refresh_token: str) -> AuthTokens:
        """Token-uri noi în schimbul unui token de reînnoire valid; face commit.

        401 `INVALID_REFRESH_TOKEN`: token necunoscut, expirat sau al unei sesiuni
        încheiate. 401 `REFRESH_TOKEN_REUSED`: token deja rotit (sesiunea se
        încheie). 403 `ACCOUNT_SUSPENDED`: contul a fost suspendat între timp.
        """
        digest = hash_token(refresh_token)
        now = now_local()
        session = self.db.scalar(
            select(AuthSession)
            .where(AuthSession.refresh_token_hash == digest)
            .with_for_update()
        )
        if session is None:
            self._reject_reuse(digest, now)
            raise UnauthorizedError(_INVALID, code="INVALID_REFRESH_TOKEN")
        # Comparația în timp constant (amprenta a fost găsită prin index, dar
        # verificarea explicită nu costă nimic).
        if not hmac.compare_digest(session.refresh_token_hash, digest):
            raise UnauthorizedError(_INVALID, code="INVALID_REFRESH_TOKEN")
        if session.revoked_at is not None or session.expires_at <= now:
            raise UnauthorizedError(_INVALID, code="INVALID_REFRESH_TOKEN")

        user = self.db.get(User, session.user_id)
        if user is None:
            raise UnauthorizedError(_INVALID, code="INVALID_REFRESH_TOKEN")
        if user.access_status == AccessStatus.SUSPENDED:
            self._revoke(session, REASON_SUSPENDED, now)
            self.db.commit()
            raise ForbiddenError(
                "Accesul contului tău a fost suspendat. Contactează "
                "administratorul bazei sportive.",
                code="ACCOUNT_SUSPENDED",
            )

        token = _new_refresh_token()
        session.previous_token_hash = session.refresh_token_hash
        session.refresh_token_hash = hash_token(token)
        session.last_used_at = now
        session.expires_at = now + self._refresh_ttl()
        self.db.commit()
        return self._tokens(user, session, token, None)

    def _reject_reuse(self, digest: str, now: datetime) -> None:
        """Un token deja rotit: încheie sesiunea lui și răspunde 401."""
        stolen = self.db.scalar(
            select(AuthSession)
            .where(AuthSession.previous_token_hash == digest)
            .with_for_update()
        )
        if stolen is None:
            return
        if stolen.revoked_at is None:
            self._revoke(stolen, REASON_REUSE, now)
            self.db.commit()
        raise UnauthorizedError(
            "Sesiunea a fost încheiată din motive de securitate. "
            "Autentifică-te din nou.",
            code="REFRESH_TOKEN_REUSED",
        )

    # ---------- POST /auth/logout ----------
    def logout(self, user: User, session_id: int | None) -> None:
        """Încheie sesiunea curentă (din `sid`-ul token-ului de acces); face commit.

        Un token fără `sid` (emis în afara unei sesiuni) nu are ce încheia.
        """
        if session_id is not None:
            session = self.db.get(AuthSession, session_id, with_for_update=True)
            if (
                session is not None
                and session.user_id == user.id
                and session.revoked_at is None
            ):
                self._revoke(session, REASON_LOGOUT, now_local())
        self.db.commit()

    # ---------- folosite de alte servicii ----------
    def revoke_all(self, user_id: int, reason: str) -> int:
        """Încheie toate sesiunile active ale unui utilizator (fără commit).

        Folosită la suspendarea contului. Întoarce câte sesiuni a încheiat.
        """
        result = self.db.execute(
            update(AuthSession)
            .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now_local(), revoked_reason=reason)
        )
        return result.rowcount or 0

    def is_active(self, session_id: int, user_id: int) -> bool:
        """Sesiunea există, este a utilizatorului și nu a fost încheiată.

        Expirarea token-ului de reînnoire nu contează aici: token-ul de acces are
        propria expirare, mai scurtă.
        """
        session = self.db.get(AuthSession, session_id)
        return (
            session is not None
            and session.user_id == user_id
            and session.revoked_at is None
        )

    def delete_old(self) -> int:
        """Șterge sesiunile încheiate sau expirate de mai mult de `RETENTION_DAYS`
        zile; face commit. Întoarce câte rânduri a șters."""
        limit = now_local() - timedelta(days=RETENTION_DAYS)
        result = self.db.execute(
            AuthSession.__table__.delete().where(
                (AuthSession.revoked_at < limit) | (AuthSession.expires_at < limit)
            )
        )
        self.db.commit()
        return result.rowcount or 0

    # ---------- intern ----------
    def _refresh_ttl(self) -> timedelta:
        return timedelta(days=self.settings.jwt_refresh_ttl_days)

    @staticmethod
    def _revoke(session: AuthSession, reason: str, now: datetime) -> None:
        session.revoked_at = now
        session.revoked_reason = reason

    def _enforce_limit(self, user_id: int, *, keep_id: int, now: datetime) -> None:
        """Peste `MAX_ACTIVE_SESSIONS` sesiuni active: le încheie pe cele mai vechi
        (după ultima folosire)."""
        active = list(
            self.db.scalars(
                select(AuthSession)
                .where(
                    AuthSession.user_id == user_id,
                    AuthSession.revoked_at.is_(None),
                    AuthSession.id != keep_id,
                )
                .order_by(AuthSession.last_used_at.desc(), AuthSession.id.desc())
                .with_for_update()
            )
        )
        for old in active[MAX_ACTIVE_SESSIONS - 1 :]:
            self._revoke(old, REASON_LIMIT, now)

    def _tokens(
        self,
        user: User,
        session: AuthSession,
        refresh_token: str,
        redirect_to: str | None,
    ) -> AuthTokens:
        """Răspunsul `AuthTokens` din Swagger."""
        return AuthTokens(
            access_token=create_access_token(user.id, user.role, session.id),
            refresh_token=refresh_token,
            expires_in=int(access_token_ttl().total_seconds()),
            user=UserService.present(user),
            redirect_to=redirect_to,
        )
