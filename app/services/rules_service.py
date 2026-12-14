"""Regulamentul platformei (`GET /rules`) și listele publice de filtre.

Textele regulilor folosesc valorile din configurare (durata intervalului, cota
lunară, timpul pentru plată, anularea, reminderul), deci rămân corecte dacă
acestea se schimbă din `.env`.
"""

from app.core.config import Settings, get_settings
from app.schemas.facility import Amenity, Sport
from app.schemas.rules import Rule, RuleParameters, RulesOut
from app.services.facility_catalog import AMENITY_LABELS, SPORT_LABELS

# Versiunea textelor; se schimbă când se modifică formularea regulilor.
RULES_VERSION = "2026-12"
CURRENCY = "RON"


def list_sports() -> list[Sport]:
    """Toate sporturile cunoscute, în ordinea din catalog."""
    return [Sport(code=code.value, label=label) for code, label in SPORT_LABELS.items()]


def list_amenities() -> list[Amenity]:
    """Toate dotările cunoscute, în ordinea din catalog."""
    return [
        Amenity(code=code.value, label=label) for code, label in AMENITY_LABELS.items()
    ]


def _hours(minutes: int) -> str:
    """„2 ore”, „1 oră” sau „90 de minute” (pentru texte)."""
    if minutes % 60:
        return f"{minutes} de minute" if minutes >= 20 else f"{minutes} minute"
    hours = minutes // 60
    if hours == 1:
        return "o oră"
    return f"{hours} de ore" if hours >= 20 else f"{hours} ore"


def _count(n: int, one: str, many: str) -> str:
    """Numărul cu substantivul acordat în română („1 rezervare”, „4 rezervări”,
    „20 de rezervări”)."""
    if n == 1:
        return f"o {one}"
    return f"{n} de {many}" if n >= 20 else f"{n} {many}"


def get_rules(settings: Settings | None = None) -> RulesOut:
    """Regulile, cu valorile curente din configurare."""
    s = settings or get_settings()
    included = _count(s.monthly_included_bookings, "rezervare", "rezervări")
    slot = _hours(s.slot_minutes)
    payment = _hours(s.payment_timeout_minutes)
    notice = _hours(s.min_cancel_notice_hours * 60)
    reminder = _hours(s.reminder_lead_minutes)
    offer = _hours(s.waitlist_offer_ttl_minutes)
    rules = [
        Rule(
            code="01",
            title="Identitate și acces",
            description=(
                "Autentificarea se face cu contul instituțional USV (SSO). Rolul de "
                "student sau de cadru didactic se recunoaște automat. Un cont "
                "suspendat nu mai poate face rezervări."
            ),
        ),
        Rule(
            code="02",
            title="Rezervări la preț redus",
            description=(
                f"Studenții și cadrele didactice au {included} pe lună la preț "
                "redus; următoarele se plătesc la preț întreg. Rezervările la preț "
                "redus se reînnoiesc la începutul fiecărei luni."
            ),
        ),
        Rule(
            code="03",
            title="Intervale și capacitate",
            description=(
                f"O rezervare durează {slot}, începe la oră fixă și se face în "
                "programul facilității, nu în trecut. O facilitate primește cel mult "
                "atâtea rezervări simultane câte permite capacitatea ei (de exemplu, "
                "bazinul are 4 culoare)."
            ),
        ),
        Rule(
            code="04",
            title="Plată",
            description=(
                f"Intervalul ales este ținut {payment} pentru plată. Dacă plata nu "
                "se face în acest timp, rezervarea se anulează automat, iar locul "
                "devine din nou disponibil."
            ),
        ),
        Rule(
            code="05",
            title="Anulare și rambursare",
            description=(
                f"Anularea și mutarea se fac cu cel puțin {notice} înainte de "
                "începerea rezervării; plata se rambursează integral. O rezervare "
                f"neplătită se poate anula oricând. Cu {reminder} înainte primești "
                "un reminder din care poți elibera rapid locul."
            ),
        ),
        Rule(
            code="06",
            title="Lista de așteptare",
            description=(
                "Dacă intervalul dorit este ocupat, te poți înscrie pe lista de "
                "așteptare. Când locul se eliberează primești o ofertă, valabilă "
                f"{offer}, pe care o poți accepta sau refuza."
            ),
        ),
        Rule(
            code="07",
            title="Prioritate universitară",
            description=(
                "Cursurile și evenimentele universității blochează intervalele. "
                "Rezervările suprapuse se anulează, cu rambursare integrală și "
                "notificare către titular."
            ),
        ),
        Rule(
            code="08",
            title="Mentenanță",
            description=(
                "Închiderea unei facilități pentru mentenanță, reparații sau "
                "curățenie anulează rezervările afectate, cu rambursare și "
                "notificare. Facilitatea se redeschide numai după confirmarea "
                "siguranței."
            ),
        ),
    ]
    return RulesOut(
        version=RULES_VERSION,
        rules=rules,
        parameters=RuleParameters(
            slot_duration_minutes=s.slot_minutes,
            monthly_included_bookings=s.monthly_included_bookings,
            payment_timeout_minutes=s.payment_timeout_minutes,
            currency=CURRENCY,
            min_cancellation_notice_hours=s.min_cancel_notice_hours,
            # Reminderul se configurează în minute; contractul cere ore întregi.
            reminder_lead_hours=s.reminder_lead_minutes // 60,
            timezone=s.timezone,
        ),
    )
