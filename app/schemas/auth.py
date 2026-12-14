"""Scheme pentru autentificare (conform schemei `AuthTokens` din Swagger)."""

from pydantic import ConfigDict, Field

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
