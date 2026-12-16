"""Înregistrarea, confirmarea e-mailului și autentificarea publicului extern."""

import re
from datetime import timedelta
from email.message import EmailMessage
from html import escape

import jwt
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError, ConflictError, ForbiddenError
from app.core.passwords import hash_password
from app.core.security import EMAIL_VERIFICATION, decode_token, encode_token
from app.models import AccessStatus, User, UserRole
from app.schemas.auth import (
    AuthTokens,
    ExternalLoginRequest,
    ExternalRegisterRequest,
    ExternalRegisterResponse,
    PasswordLoginRequest,
)
from app.services.notification_senders import DeliveryError, send_email
from app.services.password_auth_service import PasswordAuthService

EMAIL_VERIFICATION_TTL = timedelta(hours=24)
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ExternalAuthService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def register(self, body: ExternalRegisterRequest) -> ExternalRegisterResponse:
        """Creează un cont neverificat și trimite un link de confirmare."""
        email = body.email.strip().lower()
        if not _EMAIL_PATTERN.fullmatch(email):
            raise AppError(
                "Introdu o adresă de e-mail validă.", code="VALIDATION_ERROR"
            )
        if self._find(email) is not None:
            raise self._already_registered()

        first_name, last_name = self._split_name(body.name)
        user = User(
            email=email,
            first_name=first_name,
            last_name=last_name,
            password_hash=hash_password(body.password),
            role=UserRole.EXTERNAL,
            access_status=AccessStatus.UNVERIFIED,
        )
        self.db.add(user)
        try:
            self.db.flush()
        except IntegrityError as exc:
            self.db.rollback()
            raise self._already_registered() from exc

        token = encode_token(
            EMAIL_VERIFICATION,
            {"sub": str(user.id)},
            EMAIL_VERIFICATION_TTL,
        )
        try:
            delivered = send_email(self._verification_email(user, token))
        except DeliveryError as exc:
            self.db.rollback()
            raise AppError(
                "E-mailul de verificare nu a putut fi trimis. Încearcă din nou.",
                code="EMAIL_DELIVERY_FAILED",
                status_code=503,
                title="Service Unavailable",
            ) from exc
        if not delivered:
            self.db.rollback()
            raise AppError(
                "E-mailurile sunt simulate. Configurează SMTP pentru a trimite "
                "linkul de verificare.",
                code="EMAIL_DELIVERY_DISABLED",
                status_code=503,
                title="Service Unavailable",
            )

        self.db.commit()
        return ExternalRegisterResponse(
            user_id=user.id,
            email_verification_required=True,
        )

    def verify_email(self, token: str) -> None:
        """Activează contul doar pentru un token de verificare valid."""
        try:
            payload = decode_token(EMAIL_VERIFICATION, token)
        except jwt.ExpiredSignatureError as exc:
            raise AppError(
                "Linkul de verificare a expirat. Solicită un link nou.",
                code="EMAIL_VERIFICATION_EXPIRED",
                status_code=410,
                title="Gone",
            ) from exc
        except jwt.InvalidTokenError as exc:
            raise AppError(
                "Linkul de verificare nu este valid.",
                code="INVALID_EMAIL_VERIFICATION_TOKEN",
            ) from exc

        try:
            user_id = int(payload["sub"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AppError(
                "Linkul de verificare nu este valid.",
                code="INVALID_EMAIL_VERIFICATION_TOKEN",
            ) from exc

        user = self.db.get(User, user_id)
        if user is None or user.role != UserRole.EXTERNAL:
            raise AppError(
                "Linkul de verificare nu este valid.",
                code="INVALID_EMAIL_VERIFICATION_TOKEN",
            )
        if user.access_status == AccessStatus.SUSPENDED:
            raise ForbiddenError(
                "Accesul contului tău a fost suspendat.",
                code="ACCOUNT_SUSPENDED",
            )
        if user.access_status == AccessStatus.UNVERIFIED:
            user.access_status = AccessStatus.ACTIVE
            self.db.commit()

    def login(self, body: ExternalLoginRequest) -> AuthTokens:
        """Autentifică publicul extern și creează o sesiune comună cu fluxul USV."""
        return PasswordAuthService(self.db).login_external(
            PasswordLoginRequest(email=body.email, password=body.password)
        )

    def _find(self, email: str) -> User | None:
        return self.db.scalars(
            select(User).where(func.lower(User.email) == email)
        ).first()

    @staticmethod
    def _already_registered() -> ConflictError:
        return ConflictError(
            "Există deja un cont cu acest e-mail.",
            code="EMAIL_ALREADY_REGISTERED",
        )

    @staticmethod
    def _split_name(name: str) -> tuple[str, str]:
        parts = name.strip().split(maxsplit=1)
        first_name = parts[0]
        last_name = parts[1] if len(parts) == 2 else "-"
        if len(first_name) > 50 or len(last_name) > 50:
            raise AppError(
                "Prenumele și numele trebuie să aibă cel mult 50 de caractere.",
                code="VALIDATION_ERROR",
            )
        return first_name, last_name

    @staticmethod
    def _verification_email(user: User, token: str) -> EmailMessage:
        settings = get_settings()
        link = (
            f"{settings.frontend_url.rstrip('/')}/verifica-email"
            f"?token={token}"
        )
        message = EmailMessage()
        message["Subject"] = "USV Sport · Confirmă adresa de e-mail"
        message["From"] = settings.email_from
        message["To"] = user.email
        message.set_content(
            f"Bună, {user.first_name},\n\n"
            "Confirmă adresa de e-mail pentru contul tău USV Sport folosind linkul:\n"
            f"{link}\n\nLinkul este valabil 24 de ore."
        )
        message.add_alternative(
            "<!doctype html><html lang=\"ro\"><body>"
            f"<p>Bună, {escape(user.first_name)},</p>"
            "<p>Confirmă adresa de e-mail pentru contul tău USV Sport:</p>"
            f'<p><a href="{escape(link, quote=True)}">Confirmă adresa</a></p>'
            "<p>Linkul este valabil 24 de ore.</p>"
            "</body></html>",
            subtype="html",
        )
        return message
