"""Endpoint-uri publice (fără autentificare): sporturile, dotările și
regulamentul platformei. Toate trei sunt în `PUBLIC` din
`tests/test_authorization.py`."""

from fastapi import APIRouter, Response

from app.schemas.facility import Amenity, Sport
from app.schemas.rules import RulesOut
from app.services.rules_service import get_rules, list_amenities, list_sports

router = APIRouter(tags=["Public"])

# Datele se schimbă doar la o nouă versiune a serverului: browserul le poate
# păstra o oră.
_CACHE = "public, max-age=3600"


@router.get("/sports", response_model=list[Sport], summary="Lista sporturilor (filtre)")
def sports(response: Response) -> list[Sport]:
    """Sporturile disponibile, pentru filtrul din catalog."""
    response.headers["Cache-Control"] = _CACHE
    return list_sports()


@router.get(
    "/amenities",
    response_model=list[Amenity],
    summary="Lista dotărilor (filtre)",
    description=(
        "Dotările disponibile (vestiare, dușuri, nocturnă, accesibilitate etc.)."
    ),
)
def amenities(response: Response) -> list[Amenity]:
    """Dotările disponibile, pentru filtrul din catalog."""
    response.headers["Cache-Control"] = _CACHE
    return list_amenities()


@router.get(
    "/rules",
    response_model=RulesOut,
    summary="Regulamentul platformei",
    description=(
        "Regulile afișate în „Ajutor și regulament” (prețuri, rezervări la preț "
        "redus, plată, anulare și rambursare, prioritate, mentenanță), cu valorile "
        "curente din configurare în `parameters`."
    ),
)
def rules(response: Response) -> RulesOut:
    """Regulamentul, cu valorile din configurare."""
    response.headers["Cache-Control"] = _CACHE
    return get_rules()
