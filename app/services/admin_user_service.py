"""KAN-81: directorul de utilizatori și suspendarea accesului.

- `GET /admin/users`: directorul, cu căutare după nume sau e-mail, filtre pe rol
  și stare de acces, totalurile pe categorii și cota lunară a fiecăruia;
- `GET /admin/users/export`: toți utilizatorii, fișier CSV;
- `GET /admin/users/{id}`: profilul (cotă, ultima autentificare); consultarea se
  înregistrează în jurnal;
- `GET /admin/users/{id}/bookings`: rezervările utilizatorului;
- `PATCH /admin/users/{id}/access`: suspendare / reactivare, cu motiv obligatoriu.

Ce înseamnă suspendarea (aplicată în `get_current_user` și la autentificare):
contul primește 403 ACCOUNT_SUSPENDED la login și pe orice endpoint, imediat,
chiar cu un token emis înainte; nu mai primește oferte din lista de așteptare.
Identitatea instituțională, rolul și cota nu se schimbă. Rezervările deja făcute
rămân (administratorul le poate anula separat, cu motiv).

Reguli de siguranță:
- conturile de administrator nu se suspendă de aici (nici propriul cont), ca un
  administrator să nu poată bloca alt administrator sau pe sine;
- un cont neconfirmat nu se activează de aici (ar ocoli confirmarea e-mailului);
- starea cerută trebuie să fie diferită de cea actuală.
"""

from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.csv_export import csv_bytes
from app.core.exceptions import ConflictError, NotFoundError
from app.core.time import now_local, to_api
from app.models import AccessStatus, AuditEventType, User, UserRole
from app.repositories.audit_log_repository import AuditLogRepository
from app.repositories.booking_repository import BookingRepository, BookingScope
from app.repositories.user_repository import AdminUserFilters, UserRepository
from app.schemas.admin_booking import AdminBookingOut
from app.schemas.admin_user import (
    AdminUserProfile,
    AdminUserRow,
    UserTotals,
)
from app.schemas.user import UserOut
from app.services.admin_booking_service import AdminBookingService
from app.services.audit_service import AuditService
from app.services.quota_service import month_start, monthly_quota, quota_from_used
from app.services.session_service import REASON_SUSPENDED, SessionService
from app.services.user_service import UserService

# Exportul are o limită, ca o cerere să nu încarce toți utilizatorii în memorie.
EXPORT_LIMIT = 10_000

# O consultare repetată a aceluiași profil în acest interval nu se mai scrie în
# jurnal (reîncărcarea paginii nu umple jurnalul cu intrări identice).
PROFILE_VIEW_DEDUP = timedelta(minutes=10)

_ROLE_LABELS = {
    UserRole.STUDENT: "Student",
    UserRole.PROFESSOR: "Cadru didactic",
    UserRole.EXTERNAL: "Public extern",
    UserRole.ADMINISTRATOR: "Administrator",
}


def verification_label(user: User) -> str:
    """Coloana „Verificare / acces”: „SSO USV · activ”, „E-mail · neconfirmat”…"""
    external = user.role == UserRole.EXTERNAL
    source = "E-mail" if external else "SSO USV"
    access = {
        AccessStatus.ACTIVE: "verificat" if external else "activ",
        AccessStatus.SUSPENDED: "suspendat",
        AccessStatus.UNVERIFIED: "neconfirmat",
    }[user.access_status]
    return f"{source} · {access}"


def quota_label(user: User, quota) -> str:
    """„2 / 4 utilizate” (rezervări la preț redus), „Preț întreg” (public extern)
    sau „Nu se aplică” (administratori)."""
    if quota is None:
        return "Nu se aplică"
    if quota.included is not None:
        return f"{quota.used} / {quota.included} utilizate"
    return "Preț întreg"


class AdminUserService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.users = UserRepository(db)
        self.bookings = BookingRepository(db)
        self.audit = AuditService(db)

    # ---------- directorul ----------
    def list_page(
        self, filters: AdminUserFilters, page: int, page_size: int
    ) -> tuple[list[AdminUserRow], int, UserTotals]:
        users, total = self.users.list_admin(filters, page, page_size)
        first = month_start(now_local())
        used = self.bookings.count_month_by_user([u.id for u in users], first)
        rows = [self._row(u, used.get(u.id, 0), first) for u in users]
        return rows, total, self.totals()

    def totals(self) -> UserTotals:
        counts = self.users.count_by_role()
        return UserTotals(
            total=sum(counts.values()),
            students=counts.get(UserRole.STUDENT, 0),
            professors=counts.get(UserRole.PROFESSOR, 0),
            external=counts.get(UserRole.EXTERNAL, 0),
        )

    @staticmethod
    def _row(user: User, used: int, first) -> AdminUserRow:
        quota = quota_from_used(user, used, first)
        return AdminUserRow(
            id=user.id,
            name=user.full_name,
            email=user.email,
            role=user.role,
            verification=verification_label(user),
            quota_label=quota_label(user, quota),
            quota=quota,
        )

    # ---------- exportul ----------
    def export_csv(self) -> bytes:
        """Toți utilizatorii, CSV pentru Excel (UTF-8 cu BOM, „;”, fără formule)."""
        users = self.users.list_all(EXPORT_LIMIT)
        first = month_start(now_local())
        used = self.bookings.count_month_by_user([u.id for u in users], first)
        header = [
            "Nume",
            "E-mail",
            "Categorie",
            "Verificare / acces",
            "Cotă lunară",
            "Ultima autentificare",
        ]
        rows = []
        for user in users:
            row = self._row(user, used.get(user.id, 0), first)
            last = (
                to_api(user.last_login_at).isoformat(timespec="minutes")
                if user.last_login_at
                else ""
            )
            rows.append(
                [
                    row.name,
                    row.email,
                    _ROLE_LABELS[user.role],
                    row.verification,
                    row.quota_label,
                    last,
                ]
            )
        return csv_bytes(header, rows)

    # ---------- profilul ----------
    def profile(self, admin: User, user_id: int) -> AdminUserProfile:
        """Profilul; consultarea se scrie în jurnal (o dată la 10 minute)."""
        user = self._get(user_id)
        self._log_view(admin, user)
        base = UserService.present(user)
        return AdminUserProfile(
            **{name: getattr(base, name) for name in UserOut.model_fields},
            quota=monthly_quota(self.db, user, now_local()),
            last_login_at=user.last_login_at,
        )

    def _log_view(self, admin: User, user: User) -> None:
        last = AuditLogRepository(self.db).last_profile_view(admin.id, user.id)
        if last is not None and now_local() - last.occurred_at < PROFILE_VIEW_DEDUP:
            return
        self.audit.record(
            AuditEventType.USER_PROFILE_VIEWED,
            "Profil consultat",
            actor_id=admin.id,
            description=user.full_name,
            result="Consultat",
            reference=f"U-{user.id}",
            target_user_id=user.id,
        )
        self.db.commit()

    # ---------- rezervările ----------
    def bookings_page(
        self, user_id: int, page: int, page_size: int
    ) -> tuple[list[AdminBookingOut], int]:
        """Rezervările utilizatorului, cele mai recente întâi, cu plata fiecăreia."""
        self._get(user_id)
        items, total = self.bookings.list_for_user(
            user_id, BookingScope.ALL, now_local(), page, page_size
        )
        presenter = AdminBookingService(self.db)
        payments = presenter.payments.by_bookings(b.id for b in items)
        return [presenter.present(b, payments.get(b.id)) for b in items], total

    # ---------- accesul ----------
    def change_access(
        self, admin: User, user_id: int, status: str, reason: str
    ) -> User:
        """Suspendă sau reactivează un cont, cu motiv; totul într-o tranzacție."""
        user = self.users.get_for_update(user_id)
        if user is None:
            raise NotFoundError(f"Utilizatorul {user_id} nu există.")
        if user.role == UserRole.ADMINISTRATOR:
            raise ConflictError(
                "Accesul conturilor de administrator nu se poate schimba de aici.",
                code="ADMIN_ACCESS_PROTECTED",
            )
        if user.access_status == AccessStatus.UNVERIFIED:
            raise ConflictError(
                "Contul nu este confirmat; accesul nu poate fi schimbat de aici.",
                code="ACCOUNT_UNVERIFIED",
            )
        target = AccessStatus(status)
        if user.access_status == target:
            raise ConflictError(
                "Accesul este deja suspendat."
                if target == AccessStatus.SUSPENDED
                else "Accesul este deja activ.",
                code="ACCESS_UNCHANGED",
            )

        user.access_status = target
        suspended = target == AccessStatus.SUSPENDED
        if suspended:
            # Sesiunile deschise se încheie: token-urile de reînnoire nu mai pot fi
            # folosite (token-urile de acces primesc oricum 403 ACCOUNT_SUSPENDED).
            SessionService(self.db).revoke_all(user.id, REASON_SUSPENDED)
        self.audit.record(
            AuditEventType.USER_ACCESS_CHANGED,
            "Acces suspendat" if suspended else "Acces reactivat",
            actor_id=admin.id,
            description=f"{user.full_name} · Motiv: {reason}",
            result="Suspendat" if suspended else "Activ",
            reference=f"U-{user.id}",
            target_user_id=user.id,
        )
        self.db.commit()
        self.db.refresh(user)
        return user

    def _get(self, user_id: int) -> User:
        user = self.users.get(user_id)
        if user is None:
            raise NotFoundError(f"Utilizatorul {user_id} nu există.")
        return user
