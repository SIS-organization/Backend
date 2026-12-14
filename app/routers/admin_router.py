"""Zona `/admin/*`: accesibilă DOAR administratorilor.

* fără autentificare → 401; autentificat dar fără rol de administrator → 403;
* garda (`require_admin`) este pusă pe ROUTER, nu pe fiecare endpoint, deci orice
  endpoint adăugat aici (Epic 9) este protejat automat, fără să se poată uita.

`fallback_router` prinde orice `/admin/...` încă neimplementat și trebuie
înregistrat ULTIMUL în `main.py`. Astfel garda se aplică pe tot prefixul:
un ne-administrator primește 403 chiar și pe o cale care nu există (nu aflăm
nimic despre ce există), iar un administrator primește 404.
"""

from fastapi import APIRouter, Depends, Request

from app.core.exceptions import NotFoundError
from app.routers import (
    admin_activities_router,
    admin_audit_router,
    admin_bookings_router,
    admin_deliveries_router,
    admin_facilities_router,
    admin_facility_reports_router,
    admin_incidents_router,
    admin_payments_router,
    admin_preferences_router,
    admin_reports_router,
    admin_schedule_router,
    admin_users_router,
)
from app.routers.dependencies import require_admin

# Endpoint-urile de administrare se adaugă aici, direct (`@router.get(...)`) sau
# ca sub-routere (`router.include_router(...)`): toate primesc garda de mai jos.
router = APIRouter(
    prefix="/admin", tags=["Admin"], dependencies=[Depends(require_admin)]
)
router.include_router(admin_activities_router.router)  # KAN-55: /admin/activities
router.include_router(admin_audit_router.router)  # KAN-59: /admin/audit-log
router.include_router(admin_incidents_router.router)  # KAN-56…58: /admin/incidents
router.include_router(admin_schedule_router.router)  # KAN-79: /admin/schedule
# KAN-80: /admin/bookings, /admin/waitlist
router.include_router(admin_bookings_router.router)
router.include_router(admin_users_router.router)  # KAN-81: /admin/users
router.include_router(admin_facilities_router.router)  # KAN-82: /admin/facilities
router.include_router(admin_reports_router.router)  # KAN-83: /admin/reports
router.include_router(admin_preferences_router.router)  # KAN-83: /admin/me/preferences
# KAN-84: /admin/notification-deliveries
router.include_router(admin_deliveries_router.router)
router.include_router(admin_payments_router.router)  # /admin/payments
# KAN-109: /admin/facility-reports (sesizările utilizatorilor)
router.include_router(admin_facility_reports_router.router)

fallback_router = APIRouter(
    prefix="/admin", dependencies=[Depends(require_admin)], include_in_schema=False
)

_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"]


@fallback_router.api_route("", methods=_METHODS)
@fallback_router.api_route("/{path:path}", methods=_METHODS)
def admin_not_found(request: Request) -> None:
    raise NotFoundError("Resursa de administrare nu există.")
