"""Endpoint-urile publice (`/sports`, `/amenities`, `/rules`) și detaliile unei
facilități (`GET /facilities/{id}`)."""

from app.core.config import get_settings
from app.services.facility_catalog import AMENITY_LABELS, SPORT_LABELS
from app.services.rules_service import get_rules
from tests.conftest import ANDREI, BAZIN, TEREN, headers


# ---------- /sports și /amenities ----------
def test_sports_are_public_and_complete(client):
    response = client.get("/v1/sports")
    assert response.status_code == 200
    assert response.json() == [
        {"code": code.value, "label": label} for code, label in SPORT_LABELS.items()
    ]
    assert {"code": "swimming", "label": "Înot"} in response.json()
    assert "max-age" in response.headers["Cache-Control"]


def test_amenities_are_public_and_complete(client):
    response = client.get("/v1/amenities")
    assert response.status_code == 200
    assert response.json() == [
        {"code": code.value, "label": label} for code, label in AMENITY_LABELS.items()
    ]


# ---------- /rules ----------
def test_rules_are_public_and_follow_swagger(client):
    response = client.get("/v1/rules")
    assert response.status_code == 200
    body = response.json()
    assert body["version"]
    codes = [rule["code"] for rule in body["rules"]]
    assert codes == sorted(codes) and len(codes) == len(set(codes))
    assert all(rule["title"] and rule["description"] for rule in body["rules"])
    assert body["parameters"] == {
        "slotDurationMinutes": 60,
        "monthlyIncludedBookings": 4,
        "paymentTimeoutMinutes": 15,
        "currency": "RON",
        "minCancellationNoticeHours": 2,
        "reminderLeadHours": 2,
        "timezone": "Europe/Bucharest",
    }


def test_rule_texts_use_the_configured_values():
    settings = get_settings().model_copy(
        update={
            "monthly_included_bookings": 6,
            "payment_timeout_minutes": 30,
            "min_cancel_notice_hours": 1,
        }
    )
    texts = " ".join(rule.description for rule in get_rules(settings).rules)
    assert "6 rezervări pe lună" in texts
    assert "30 de minute pentru plată" in texts
    assert "cu cel puțin o oră înainte" in texts


# ---------- GET /facilities/{id} ----------
def test_facility_details_match_the_catalog_item(client):
    catalog = client.get("/v1/facilities", headers=headers(ANDREI)).json()["items"]
    expected = next(item for item in catalog if item["id"] == BAZIN)
    response = client.get(f"/v1/facilities/{BAZIN}", headers=headers(ANDREI))
    assert response.status_code == 200
    assert response.json() == expected


def test_deactivated_facility_is_shown_as_closed(client, db):
    from app.models import Facility

    db.get(Facility, TEREN).is_active = False
    db.commit()
    response = client.get(f"/v1/facilities/{TEREN}", headers=headers(ANDREI))
    assert response.status_code == 200
    assert response.json()["status"] == "closed"


def test_unknown_facility_is_404(client):
    response = client.get("/v1/facilities/999", headers=headers(ANDREI))
    assert response.status_code == 404
    assert client.get("/v1/facilities/0", headers=headers(ANDREI)).status_code == 400


def test_facility_details_require_authentication(client):
    assert client.get(f"/v1/facilities/{TEREN}").status_code == 401
