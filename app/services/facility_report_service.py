"""KAN-109: sesizările utilizatorilor despre facilități.

Utilizatorul trimite o sesizare („plasa porții este ruptă”), cu o fotografie
opțională; administratorul o vede în lista lui, o ia în lucru și o rezolvă, iar
utilizatorul este anunțat (în aplicație și pe e-mail) la fiecare schimbare de
stare.

Reguli și siguranță:
- fiecare utilizator vede doar sesizările lui (a altcuiva → 404, fără să afle
  dacă există); administratorii le văd pe toate;
- cel mult `DAILY_LIMIT` sesizări pe utilizator în 24 de ore (429), ca lista
  administratorului să nu poată fi inundată;
- rezervarea indicată trebuie să fie a utilizatorului și la aceeași facilitate;
- fotografia: JPEG / PNG / WebP de cel mult 2 MB, verificată după conținut
  (primii octeți), nu doar după tipul declarat; se poate pune doar cât timp
  sesizarea este nouă;
- stările: nouă → în lucru → rezolvată (sau direct nouă → rezolvată); o
  sesizare rezolvată poate fi redeschisă (→ în lucru). Fiecare schimbare se
  scrie în jurnalul de acțiuni.
"""

from datetime import timedelta

from sqlalchemy.orm import Session

from app.core.exceptions import (
    AppError,
    ConflictError,
    NotFoundError,
    UnprocessableError,
)
from app.core.time import now_local
from app.models import (
    AuditEventType,
    FacilityReport,
    Notification,
    NotificationCategory,
    ReportStatus,
    User,
    UserRole,
)
from app.models.facility_feedback import PHOTO_MAX_BYTES
from app.repositories.booking_repository import BookingRepository
from app.repositories.facility_report_repository import FacilityReportRepository
from app.repositories.facility_repository import FacilityRepository
from app.schemas.facility_report import (
    AdminFacilityReportOut,
    FacilityReportCreate,
    FacilityReportOut,
    FacilityReportUpdate,
    ReporterOut,
    ReportStatusTotals,
)
from app.services.admin_notifications import notify_admins
from app.services.audit_service import AuditService
from app.services.notification_delivery_service import NotificationDeliveryService

DAILY_LIMIT = 10

# Schimbările de stare permise (aceeași stare = fără schimbare).
TRANSITIONS: dict[ReportStatus, set[ReportStatus]] = {
    ReportStatus.NEW: {ReportStatus.IN_PROGRESS, ReportStatus.RESOLVED},
    ReportStatus.IN_PROGRESS: {ReportStatus.RESOLVED},
    ReportStatus.RESOLVED: {ReportStatus.IN_PROGRESS},  # redeschidere
}
STATUS_LABELS = {
    ReportStatus.NEW: "Nouă",
    ReportStatus.IN_PROGRESS: "În lucru",
    ReportStatus.RESOLVED: "Rezolvată",
}

# Primii octeți ai fiecărui format de imagine acceptat.
_SIGNATURES = {
    "image/jpeg": lambda data: data[:3] == b"\xff\xd8\xff",
    "image/png": lambda data: data[:8] == b"\x89PNG\r\n\x1a\n",
    "image/webp": lambda data: data[:4] == b"RIFF" and data[8:12] == b"WEBP",
}


def code(report: FacilityReport) -> str:
    """Codul afișat (ex. „SES-12”)."""
    return f"SES-{report.id}"


def excerpt(text: str, limit: int = 80) -> str:
    """Începutul descrierii, pentru notificări și jurnal."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class FacilityReportService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.reports = FacilityReportRepository(db)
        self.facilities = FacilityRepository(db)
        self.bookings = BookingRepository(db)
        self.audit = AuditService(db)

    # ---------- utilizatorul ----------
    def create(self, user: User, body: FacilityReportCreate) -> FacilityReport:
        """Trimite o sesizare nouă."""
        facility = self.facilities.get(body.facility_id)
        if facility is None:
            raise NotFoundError(f"Facilitatea {body.facility_id} nu există.")
        if body.booking_id is not None:
            booking = self.bookings.get(body.booking_id)
            if (
                booking is None
                or booking.user_id != user.id
                or booking.facility_id != facility.id
            ):
                raise UnprocessableError(
                    "Rezervarea indicată nu este a ta sau nu este la această "
                    "facilitate.",
                    code="INVALID_BOOKING",
                )
        now = now_local()
        since = now - timedelta(hours=24)
        if self.reports.count_since(user.id, since) >= DAILY_LIMIT:
            raise AppError(
                f"Poți trimite cel mult {DAILY_LIMIT} sesizări în 24 de ore.",
                code="REPORT_LIMIT_REACHED",
                status_code=429,
                title="Too Many Requests",
            )
        report = self.reports.add(
            FacilityReport(
                user_id=user.id,
                facility_id=facility.id,
                booking_id=body.booking_id,
                description=body.description,
                status=ReportStatus.NEW,
                # Ora aplicației (aceeași cu cea a limitei de mai sus).
                created_at=now,
            )
        )
        # Administratorii o văd imediat în clopoțel (doar în aplicație).
        notify_admins(
            self.db,
            NotificationCategory.FACILITY_REPORT_NEW,
            f"Sesizare nouă: {facility.name}",
            f"{code(report)} · {user.first_name} {user.last_name}: "
            f"„{excerpt(report.description, 120)}”",
        )
        self.db.commit()
        return self._reload(report.id)

    def set_photo(
        self, user: User, report_id: int, content_type: str | None, data: bytes
    ) -> FacilityReport:
        """Pune (sau înlocuiește) fotografia unei sesizări proprii, încă noi."""
        report = self._own(user, report_id, lock=True)
        if report.status != ReportStatus.NEW:
            raise ConflictError(
                "Fotografia se poate adăuga doar cât timp sesizarea este nouă.",
                code="REPORT_NOT_EDITABLE",
            )
        media_type = (content_type or "").split(";")[0].strip().lower()
        if not data:
            raise UnprocessableError("Fotografia lipsește.", code="INVALID_PHOTO")
        if len(data) > PHOTO_MAX_BYTES:
            raise AppError(
                "Fotografia are cel mult 2 MB.",
                code="PHOTO_TOO_LARGE",
                status_code=413,
                title="Payload Too Large",
            )
        check = _SIGNATURES.get(media_type)
        if check is None or not check(data):
            raise UnprocessableError(
                "Fotografia trebuie să fie JPEG, PNG sau WebP (iar conținutul să "
                "corespundă tipului trimis în Content-Type).",
                code="INVALID_PHOTO",
            )
        report.photo = data
        report.photo_content_type = media_type
        self.db.commit()
        return self._reload(report.id)

    def list_mine(
        self, user: User, status: ReportStatus | None, page: int, page_size: int
    ) -> tuple[list[FacilityReport], int]:
        return self.reports.page(page, page_size, user_id=user.id, status=status)

    def get_mine(self, user: User, report_id: int) -> FacilityReport:
        return self._own(user, report_id)

    def photo(self, user: User, report_id: int) -> tuple[bytes, str]:
        """(conținutul, tipul) fotografiei: pentru autor sau un administrator."""
        report = self.reports.get_with_photo(report_id)
        allowed = report is not None and (
            report.user_id == user.id or user.role == UserRole.ADMINISTRATOR
        )
        if not allowed:
            raise NotFoundError(f"Sesizarea {report_id} nu există.")
        if report.photo is None:
            raise NotFoundError("Sesizarea nu are fotografie.", code="PHOTO_NOT_FOUND")
        return report.photo, report.photo_content_type

    # ---------- administratorul ----------
    def admin_list(
        self,
        status: ReportStatus | None,
        facility_id: int | None,
        page: int,
        page_size: int,
    ) -> tuple[list[FacilityReport], int, ReportStatusTotals]:
        items, total = self.reports.page(
            page, page_size, status=status, facility_id=facility_id
        )
        counts = self.reports.totals(facility_id)
        totals = ReportStatusTotals(
            new=counts.get(ReportStatus.NEW, 0),
            in_progress=counts.get(ReportStatus.IN_PROGRESS, 0),
            resolved=counts.get(ReportStatus.RESOLVED, 0),
        )
        return items, total, totals

    def admin_get(self, report_id: int) -> FacilityReport:
        report = self.reports.get(report_id)
        if report is None:
            raise NotFoundError(f"Sesizarea {report_id} nu există.")
        return report

    def admin_update(
        self, admin: User, report_id: int, body: FacilityReportUpdate
    ) -> FacilityReport:
        """Schimbă starea și / sau răspunsul. La o stare nouă, autorul este anunțat."""
        report = self.reports.get(report_id, lock=True)
        if report is None:
            raise NotFoundError(f"Sesizarea {report_id} nu există.")
        previous = report.status
        new_status = body.status if body.status is not None else previous
        if new_status != previous and new_status not in TRANSITIONS[previous]:
            raise ConflictError(
                f"O sesizare „{STATUS_LABELS[previous]}” nu poate deveni "
                f"„{STATUS_LABELS[new_status]}”.",
                code="INVALID_STATUS_TRANSITION",
                extensions={"status": previous.value},
            )
        if new_status == previous and body.admin_note is None:
            raise ConflictError(
                f"Sesizarea este deja „{STATUS_LABELS[previous]}”.",
                code="REPORT_STATUS_UNCHANGED",
            )

        now = now_local()
        if body.admin_note is not None:
            report.admin_note = body.admin_note or None  # textul gol îl șterge
        if new_status != previous:
            report.status = new_status
            if new_status == ReportStatus.RESOLVED:
                report.resolved_at, report.resolved_by_user_id = now, admin.id
            else:
                report.resolved_at = report.resolved_by_user_id = None
            self._notify(report, previous)

        self.audit.record(
            AuditEventType.REPORT_STATUS_CHANGED,
            "Sesizare actualizată",
            actor_id=admin.id,
            description=(
                f"{code(report)} · {report.facility.name} · "
                f"„{excerpt(report.description, 60)}”"
            ),
            result=(
                f"{STATUS_LABELS[previous]} → {STATUS_LABELS[new_status]}"
                if new_status != previous
                else "Răspuns actualizat"
            ),
            reference=code(report),
            target_user_id=report.user_id,
            facility_id=report.facility_id,
        )
        self.db.commit()
        return self._reload(report.id)

    # ---------- prezentare ----------
    @staticmethod
    def present(report: FacilityReport) -> FacilityReportOut:
        return FacilityReportOut(**_fields(report))

    @staticmethod
    def present_admin(report: FacilityReport) -> AdminFacilityReportOut:
        user = report.user
        return AdminFacilityReportOut(
            **_fields(report),
            reporter=ReporterOut(
                id=user.id,
                name=f"{user.first_name} {user.last_name}",
                email=user.email,
                role=user.role,
            ),
            resolved_by=report.resolved_by_user_id,
        )

    # ---------- ajutătoare ----------
    def _own(self, user: User, report_id: int, lock: bool = False) -> FacilityReport:
        """Sesizarea proprie; a altcuiva sau inexistentă → același 404."""
        report = self.reports.get(report_id, lock=lock)
        if report is None or report.user_id != user.id:
            raise NotFoundError(f"Sesizarea {report_id} nu există.")
        return report

    def _reload(self, report_id: int) -> FacilityReport:
        self.db.expire_all()
        return self.reports.get(report_id)

    def _notify(self, report: FacilityReport, previous: ReportStatus) -> None:
        """Anunță autorul (în aplicație și pe e-mail) că sesizarea și-a schimbat
        starea (fără commit)."""
        ref = code(report)
        place = report.facility.name
        about = f"„{excerpt(report.description)}”"
        if report.status == ReportStatus.RESOLVED:
            title = f"Sesizarea {ref} a fost rezolvată"
            body = (
                f"Problema semnalată la {place} ({about}) a fost rezolvată. Mulțumim!"
            )
        elif previous == ReportStatus.RESOLVED:
            title = f"Sesizarea {ref} a fost redeschisă"
            body = f"Lucrăm din nou la problema semnalată la {place} ({about})."
        else:
            title = f"Sesizarea {ref} este în lucru"
            body = (
                f"Am preluat sesizarea ta despre {place} ({about}). Te anunțăm când "
                "este rezolvată."
            )
        if report.admin_note:
            body += f" Răspunsul administratorului: {report.admin_note}"
        notification = Notification(
            user_id=report.user_id,
            category=NotificationCategory.REPORT_UPDATE,
            title=title,
            body=body,
            booking_id=report.booking_id,
        )
        self.db.add(notification)
        NotificationDeliveryService(self.db).enqueue(notification, ["email"], ref)


def _fields(report: FacilityReport) -> dict:
    """Câmpurile comune ale răspunsurilor."""
    return {
        "id": report.id,
        "code": code(report),
        "facility_id": report.facility_id,
        "facility_name": report.facility.name,
        "booking_id": report.booking_id,
        "description": report.description,
        "status": report.status,
        "has_photo": report.photo_content_type is not None,
        "admin_note": report.admin_note,
        "created_at": report.created_at,
        "updated_at": report.updated_at,
        "resolved_at": report.resolved_at,
    }
