"""Autentificare: SSO (/auth/sso/login, /auth/sso/callback), contul USV cu
e-mail și parolă (/auth/register, /auth/login), reînnoirea token-ului
(/auth/refresh) și deconectarea (/auth/logout)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import RedirectResponse

from app.core.config import get_settings
from app.routers.dependencies import CurrentSessionId, CurrentUser, DbSession
from app.schemas.auth import (
    AuthTokens,
    PasswordAuthTokens,
    PasswordLoginRequest,
    PasswordRegisterRequest,
    RefreshRequest,
)
from app.services.auth_service import AuthService
from app.services.password_auth_service import PasswordAuthService
from app.services.session_service import SessionService
from app.services.sso import SsoProvider, build_sso_provider

router = APIRouter(prefix="/auth", tags=["Auth"])

PROBLEM_RESPONSES = {
    400: {"description": "Cerere invalidă (parametri lipsă, state expirat)."},
    401: {"description": "Codul de autorizare SSO nu este valid."},
    403: {"description": "Contul instituțional nu este eligibil sau este dezactivat."},
}


def get_sso_provider(request: Request) -> SsoProvider:
    settings = get_settings()
    authorize_url = (
        str(request.url_for("mock_idp_authorize"))
        if settings.sso_mode == "mock"
        else None
    )
    return build_sso_provider(settings, mock_authorize_url=authorize_url)


Provider = Annotated[SsoProvider, Depends(get_sso_provider)]


@router.get(
    "/sso/login",
    status_code=302,
    response_class=RedirectResponse,
    summary="Pornește autentificarea SSO USV",
    description=(
        "Redirecționează (302) către furnizorul SSO al universității "
        "(OpenID Connect, Authorization Code + PKCE). Rolul (student / cadru "
        "didactic) este recunoscut automat din identitatea instituțională."
    ),
    responses={
        302: {
            "description": "Redirect către SSO.",
            "headers": {"Location": {"schema": {"type": "string", "format": "uri"}}},
        },
        400: PROBLEM_RESPONSES[400],
    },
)
def sso_login(
    db: DbSession,
    provider: Provider,
    redirect_to: Annotated[
        str | None,
        Query(
            alias="redirectTo",
            description="Ruta frontend către care se revine după autentificare.",
            examples=["/facilitati"],
        ),
    ] = None,
) -> RedirectResponse:
    url = AuthService(db, provider, get_settings()).start_login(redirect_to)
    return RedirectResponse(url, status_code=302)


@router.get(
    "/sso/callback",
    response_model=AuthTokens,
    summary="Callback SSO",
    description=(
        "Primește `code` și `state` de la SSO, creează/actualizează utilizatorul "
        "local și emite token-urile (JWT cu `sub`, `role`, `exp`)."
    ),
    responses=PROBLEM_RESPONSES,
)
def sso_callback(
    response: Response,
    db: DbSession,
    provider: Provider,
    code: Annotated[str, Query(min_length=1, max_length=4096)],
    state: Annotated[str, Query(min_length=1, max_length=4096)],
) -> AuthTokens:
    _no_store(response)
    return AuthService(db, provider, get_settings()).complete_login(code, state)


@router.post(
    "/register",
    response_model=PasswordAuthTokens,
    status_code=status.HTTP_201_CREATED,
    summary="Creează un cont USV cu e-mail și parolă",
    description=(
        "Pentru adresele `@student.usv.ro` (student) și `@usm.ro` (cadru didactic). "
        "Parola are 8–128 caractere. Contul este autentificat imediat (aceleași "
        "token-uri ca la SSO, plus `token` = `accessToken`). Adresa nu se confirmă "
        "pe e-mail, deci o adresă care are deja cont (inclusiv creat prin SSO) "
        "primește 409 `EMAIL_ALREADY_REGISTERED`."
    ),
    responses={
        400: {"description": "Date invalide (adresă neinstituțională, parolă scurtă)."},
        409: {"description": "Există deja un cont cu această adresă."},
    },
)
def register(
    body: PasswordRegisterRequest, response: Response, db: DbSession
) -> PasswordAuthTokens:
    _no_store(response)
    return PasswordAuthService(db).register(body)


@router.post(
    "/login",
    response_model=PasswordAuthTokens,
    summary="Autentificare USV cu e-mail și parolă",
    description=(
        "Pentru conturile create cu `/auth/register`. Cont inexistent, fără parolă "
        "(doar SSO) sau parolă greșită → același 401 `INVALID_CREDENTIALS`. După 5 "
        "parole greșite consecutive, 15 minute de blocare (429 `LOGIN_LOCKED`). "
        "Administratorii intră doar prin SSO (403 `SSO_REQUIRED`); cont suspendat → "
        "403 `ACCOUNT_SUSPENDED`."
    ),
    responses={
        401: {"description": "E-mail sau parolă greșite."},
        403: {"description": "Administrator (doar SSO), cont extern sau suspendat."},
        429: {"description": "Prea multe încercări greșite."},
    },
)
def login(
    body: PasswordLoginRequest, response: Response, db: DbSession
) -> PasswordAuthTokens:
    _no_store(response)
    return PasswordAuthService(db).login(body)


@router.post(
    "/refresh",
    response_model=AuthTokens,
    summary="Reînnoiește tokenul de acces",
    description=(
        "Primește `refreshToken` (de la autentificare sau de la reînnoirea "
        "anterioară) și întoarce token-uri noi. Token-ul de reînnoire se schimbă "
        "la fiecare apel: cel trimis nu mai este valabil. Prezentarea din nou a "
        "unui token deja schimbat încheie sesiunea (401 `REFRESH_TOKEN_REUSED`). "
        "Token necunoscut, expirat sau al unei sesiuni încheiate → 401 "
        "`INVALID_REFRESH_TOKEN`; cont suspendat → 403 `ACCOUNT_SUSPENDED`."
    ),
    responses={
        401: {"description": "Token de reînnoire invalid, expirat sau refolosit."},
        403: {"description": "Contul a fost suspendat."},
    },
)
def refresh_tokens(
    body: RefreshRequest, response: Response, db: DbSession
) -> AuthTokens:
    _no_store(response)
    return SessionService(db).refresh(body.refresh_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Deconectare",
    description=(
        "Invalidează sesiunea curentă („Deconectează-mă”): token-ul de reînnoire "
        "nu mai poate fi folosit, iar token-ul de acces nu mai este acceptat."
    ),
    responses={401: {"description": "Neautentificat."}},
)
def logout(user: CurrentUser, session_id: CurrentSessionId, db: DbSession) -> Response:
    SessionService(db).logout(user, session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _no_store(response: Response) -> None:
    """Răspunsul conține token-uri: nu are voie să fie păstrat în cache (RFC 6749)."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
