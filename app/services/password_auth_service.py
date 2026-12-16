"""Contul USV cu e-mail și parolă: `POST /auth/register` și `POST /auth/login`.

Varianta pe care o folosește acum pagina „Cont USV” din frontend, alături de SSO.

Reguli:

- Doar adrese instituționale: `@student.usv.ro` → student, `@usm.ro` → cadru
  didactic (aceeași regulă ca la SSO, `app/services/sso/roles.py`).
- **Adresa nu este confirmată pe e-mail** (deocamdată). De aceea o adresă care are
  deja cont (creat prin SSO, din datele de pornire sau înregistrat înainte) NU poate
  primi o parolă de aici: altfel oricine ar putea prelua contul altcuiva. Când se va
  adăuga confirmarea pe e-mail, conturile existente vor putea primi și parolă.
- **Administratorii nu își pot crea cont de aici** (rolul se stabilește din adresă:
  student sau cadru didactic). Un administrator existent primește parola doar din
  linia de comandă, pe server: `python -m app.cli seteaza-parola <email>`
  (`app/cli.py`), apoi intră din aceeași pagină ca ceilalți.
- Răspunsul pentru „cont inexistent”, „cont fără parolă” și „parolă greșită” este
  același (401 `INVALID_CREDENTIALS`), iar verificarea durează la fel de mult,
  deci nu se poate afla ce adrese au cont.
- După `MAX_FAILED_ATTEMPTS` parole greșite consecutive, autentificarea cu parolă a
  contului se blochează `LOCK_MINUTES` minute (429 `LOGIN_LOCKED`).

Parolele se păstrează doar ca hash scrypt (`app/core/passwords.py`). Autentificarea
reușită deschide o sesiune ca la SSO (`SessionService`: token de acces și de
reînnoire).
"""

import math
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, ForbiddenError
from app.core.passwords import DUMMY_HASH, hash_password, verify_password
from app.core.time import now_local
from app.models import AccessStatus, User, UserRole
from app.schemas.auth import (
    AuthTokens,
    PasswordAuthTokens,
    PasswordLoginRequest,
    PasswordRegisterRequest,
)
from app.services.session_service import SessionService
from app.services.sso.roles import STAFF_DOMAIN, STUDENT_DOMAIN

MAX_FAILED_ATTEMPTS = 5
LOCK_MINUTES = 15

_INVALID = (
    "E-mailul sau parola nu sunt corecte. Dacă ai intrat până acum cu SSO-ul USV, "
    "folosește în continuare SSO."
)


def _role_for_email(email: str) -> UserRole:
    """Rolul după domeniul adresei (schema a verificat deja că este unul din două)."""
    domain = email.rpartition("@")[2]
    if domain == STAFF_DOMAIN:
        return UserRole.PROFESSOR
    if domain == STUDENT_DOMAIN:
        return UserRole.STUDENT
    raise AppError(
        "Folosește o adresă @student.usv.ro sau @usm.ro.", code="VALIDATION_ERROR"
    )


def _with_token(tokens: AuthTokens) -> PasswordAuthTokens:
    """Adaugă `token` (= `accessToken`), câmpul citit de frontend."""
    return PasswordAuthTokens(**tokens.model_dump(), token=tokens.access_token)


class PasswordAuthService:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ---------- POST /auth/register ----------
    def register(self, body: PasswordRegisterRequest) -> PasswordAuthTokens:
        """Creează contul și îl autentifică imediat; face commit.

        409 `EMAIL_ALREADY_REGISTERED` dacă adresa are deja cont (vezi mai sus).
        """
        role = _role_for_email(body.email)
        if self._find(body.email, lock=False) is not None:
            raise self._already_registered()
        user = User(
            email=body.email,
            first_name=body.first_name,
            last_name=body.last_name,
            password_hash=hash_password(body.password),
            role=role,
            last_login_at=now_local(),
        )
        self.db.add(user)
        try:
            self.db.flush()
        except IntegrityError as exc:
            # Două înregistrări simultane cu aceeași adresă: a câștigat cealaltă.
            self.db.rollback()
            raise self._already_registered() from exc
        return _with_token(SessionService(self.db).start(user))

    @staticmethod
    def _already_registered() -> ConflictError:
        return ConflictError(
            "Există deja un cont cu această adresă. Intră în cont sau folosește "
            "SSO-ul USV.",
            code="EMAIL_ALREADY_REGISTERED",
        )

    # ---------- POST /auth/login ----------
    def login(self, body: PasswordLoginRequest) -> PasswordAuthTokens:
        """Autentificarea cu e-mail și parolă; face commit."""
        return _with_token(self._login(body, allow_external=False))

    def login_external(self, body: PasswordLoginRequest) -> AuthTokens:
        """Autentificarea publicului extern prin aceleași parole și sesiuni."""
        return self._login(body, allow_external=True)

    def _login(
        self, body: PasswordLoginRequest, *, allow_external: bool
    ) -> AuthTokens:
        now = now_local()
        user = self._find(body.email, lock=True)
        if user is None:
            # Aceeași durată ca o verificare reală (nu dezvăluim că adresa nu există).
            verify_password(body.password, DUMMY_HASH)
            raise self._invalid()

        if user.login_locked_until is not None and user.login_locked_until > now:
            seconds = (user.login_locked_until - now).total_seconds()
            minutes = max(1, math.ceil(seconds / 60))
            raise AppError(
                "Prea multe încercări greșite. Încearcă din nou peste "
                f"{minutes} {'minut' if minutes == 1 else 'minute'} sau folosește "
                "SSO-ul USV.",
                code="LOGIN_LOCKED",
                status_code=429,
                title="Too Many Requests",
                extensions={"retryAfterSeconds": math.ceil(seconds)},
            )

        # Un cont doar SSO are în `password_hash` un marcaj care nu se potrivește
        # cu nicio parolă: răspunsul este cel de la parola greșită.
        if not verify_password(body.password, user.password_hash):
            self._record_failure(user, now)
            self.db.commit()
            raise self._invalid()

        # Parola este corectă: abia acum spunem de ce nu se poate intra.
        user.failed_login_attempts = 0
        user.login_locked_until = None
        if user.role == UserRole.EXTERNAL:
            if not allow_external:
                self.db.commit()
                raise ForbiddenError(
                    "Contul de public extern are propria autentificare.",
                    code="EXTERNAL_ACCOUNT",
                )
            if user.access_status == AccessStatus.UNVERIFIED:
                self.db.commit()
                raise ForbiddenError(
                    "Verifică adresa de e-mail înainte de autentificare.",
                    code="EMAIL_NOT_VERIFIED",
                )
        elif allow_external:
            self.db.commit()
            raise self._invalid()
        if user.access_status == AccessStatus.SUSPENDED:
            self.db.commit()
            raise ForbiddenError(
                "Accesul contului tău a fost suspendat. Contactează "
                "administratorul bazei sportive.",
                code="ACCOUNT_SUSPENDED",
            )
        user.last_login_at = now
        return SessionService(self.db).start(user)

    # ---------- intern ----------
    def _find(self, email: str, *, lock: bool) -> User | None:
        """Contul cu această adresă (fără diferență între litere mari și mici).

        Cu `lock`, rândul rămâne blocat până la commit, ca încercările simultane
        să fie numărate corect.
        """
        query = select(User).where(func.lower(User.email) == email.strip().lower())
        if lock:
            query = query.with_for_update()
        return self.db.scalars(query).first()

    @staticmethod
    def _record_failure(user: User, now) -> None:
        """O parolă greșită; la a `MAX_FAILED_ATTEMPTS`-a contul se blochează."""
        user.failed_login_attempts += 1
        if user.failed_login_attempts >= MAX_FAILED_ATTEMPTS:
            user.failed_login_attempts = 0
            user.login_locked_until = now + timedelta(minutes=LOCK_MINUTES)

    @staticmethod
    def _invalid() -> AppError:
        return AppError(
            _INVALID, code="INVALID_CREDENTIALS", status_code=401, title="Unauthorized"
        )
