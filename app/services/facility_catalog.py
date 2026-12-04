"""Codurile și etichetele sporturilor și dotărilor (conform Swagger).

Sporturile și dotările fiecărei facilități se păstrează în baza de date
(KAN-82, coloanele `sports` și `amenities`); aici sunt doar valorile permise,
etichetele afișate și tipul intern dedus din sportul principal.
"""

from collections.abc import Iterable
from enum import Enum

from app.models.enums import FacilityType


class SportCode(str, Enum):
    FOOTBALL = "football"
    FITNESS = "fitness"
    SWIMMING = "swimming"
    BASKETBALL = "basketball"
    VOLLEYBALL = "volleyball"
    TENNIS = "tennis"


class AmenityCode(str, Enum):
    CHANGING_ROOMS = "changing_rooms"
    SHOWERS = "showers"
    FLOODLIGHTS = "floodlights"
    ACCESSIBILITY = "accessibility"
    CARDIO = "cardio"
    WEIGHTS = "weights"
    SWIM_LANES = "swim_lanes"
    BLEACHERS = "bleachers"
    SPORTS_FLOORING = "sports_flooring"


SPORT_LABELS = {
    SportCode.FOOTBALL: "Fotbal",
    SportCode.FITNESS: "Fitness",
    SportCode.SWIMMING: "Înot",
    SportCode.BASKETBALL: "Baschet",
    SportCode.VOLLEYBALL: "Volei",
    SportCode.TENNIS: "Tenis",
}

AMENITY_LABELS = {
    AmenityCode.CHANGING_ROOMS: "Vestiare",
    AmenityCode.SHOWERS: "Dușuri",
    AmenityCode.FLOODLIGHTS: "Nocturnă",
    AmenityCode.ACCESSIBILITY: "Accesibilitate",
    AmenityCode.CARDIO: "Aparate cardio",
    AmenityCode.WEIGHTS: "Greutăți",
    AmenityCode.SWIM_LANES: "Culoare de înot",
    AmenityCode.BLEACHERS: "Tribune",
    AmenityCode.SPORTS_FLOORING: "Parchet sportiv",
}


# Tipul intern al facilității (coloana `type`) se deduce din primul sport ales.
TYPE_FOR_SPORT = {
    SportCode.FOOTBALL: FacilityType.FOOTBALL_FIELD,
    SportCode.FITNESS: FacilityType.GYM,
    SportCode.SWIMMING: FacilityType.SWIMMING_POOL,
    SportCode.BASKETBALL: FacilityType.SPORTS_HALL,
    SportCode.VOLLEYBALL: FacilityType.SPORTS_HALL,
    SportCode.TENNIS: FacilityType.SPORTS_HALL,
}


def type_for_sports(sports: list[SportCode]) -> FacilityType:
    """Tipul intern după sportul principal (primul din listă)."""
    return TYPE_FOR_SPORT[sports[0]]


def known_sports(codes: Iterable[str]) -> list[SportCode]:
    """Codurile din baza de date transformate în `SportCode` (necunoscutele se sar;
    constrângerea din DB nu le lasă oricum să ajungă acolo)."""
    valid = {code.value for code in SportCode}
    return [SportCode(code) for code in codes if code in valid]


def known_amenities(codes: Iterable[str]) -> list[AmenityCode]:
    """La fel ca `known_sports`, pentru dotări."""
    valid = {code.value for code in AmenityCode}
    return [AmenityCode(code) for code in codes if code in valid]
