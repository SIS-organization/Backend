"""Scheme pentru autentificare (conform schemei `AuthTokens` din Swagger)."""

from typing import Annotated

from pydantic import ConfigDict, Field, StringConstraints, field_validator

from app.schemas.common import CamelModel
from app.schemas.user import UserOut


class AuthTokens(CamelModel):
    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int  # secunde
    user: UserOut
    # Extra față de Swagger: ruta frontend cerută la login (`redirectTo`), ca
    # frontend-ul să știe unde îl duce după autentificare.
    redirect_to: str | None = None


class RefreshRequest(CamelModel):
    """Corpul `POST /auth/refresh`: token-ul de reînnoire primit la autentificare
    sau la reînnoirea anterioară. Câmpuri în plus → 422."""

    model_config = ConfigDict(extra="forbid")

    # Token-urile emise au 43 de caractere; limita oprește corpuri uriașe.
    refresh_token: str = Field(min_length=1, max_length=256)


# Adresele instituționale acceptate la contul USV cu parolă (ca în frontend):
# studenți `@student.usv.ro`, cadre didactice `@usm.ro`.
UsvEmail = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=100,
        # Litere mari sau mici: adresa se salvează cu litere mici (`to_lower`).
        pattern=r"(?i)^[a-z0-9._%+-]+@(student\.usv|usm)\.ro$",
    ),
]
# Parola: cel puțin 8 caractere; limita de sus oprește parolele uriașe (hash-ul
# lor ar consuma inutil procesorul).
Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
PersonName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]


class PasswordLoginRequest(CamelModel):
    """Corpul `POST /auth/login` (contul USV cu e-mail și parolă)."""

    model_config = ConfigDict(extra="forbid")

    # La autentificare nu verificăm forma adresei: orice adresă greșită primește
    # același răspuns ca o parolă greșită.
    email: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=128)


class PasswordRegisterRequest(CamelModel):
    """Corpul `POST /auth/register`: contul USV nou cu e-mail și parolă."""

    model_config = ConfigDict(extra="forbid")

    email: UsvEmail
    password: Password
    first_name: PersonName
    last_name: PersonName

    @field_validator("password")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        """Parola nu poate fi doar din spații."""
        if not value.strip():
            raise ValueError("Parola nu poate conține doar spații.")
        return value


class PasswordAuthTokens(AuthTokens):
    """Răspunsul autentificării cu parolă: `AuthTokens` plus `token` (același cu
    `accessToken`), câmpul pe care îl citește pagina „Cont USV” din frontend."""

    token: str
