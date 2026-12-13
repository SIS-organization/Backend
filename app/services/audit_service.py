"""KAN-59: jurnalul de acțiuni – cine, ce și când.

`record()` NU face commit: intrarea se salvează în aceeași tranzacție cu acțiunea
jurnalizată. Dacă acțiunea eșuează, nu rămâne nicio intrare; dacă intrarea nu poate
fi scrisă, acțiunea este anulată. Astfel jurnalul nu poate rămâne în urmă.
Tabela acceptă doar adăugări (un trigger din DB refuză UPDATE și DELETE).
"""

from datetime import datetime

from sqlalchemy.orm import Session

from app.core.csv_export import csv_bytes
from app.core.time import now_local, to_api
from app.models import AuditEventType, AuditLogEntry, Booking, User
from app.models.enums import CancellationSource
from app.repositories.audit_log_repository import AuditFilters, AuditLogRepository
from app.schemas.audit_log import AuditActor, AuditLogEntryOut

# Exportul are o limită, ca o cerere să nu poată încărca tot jurnalul în memorie.
EXPORT_LIMIT = 10_000

# Numele afișate în export (aceleași etichete ca în interfață).
_TYPE_LABELS = {
    AuditEventType.MAINTENANCE_CLOSURE: "Închidere de mentenanță",
    AuditEventType.BOOKING_CANCELLED: "Rezervare anulată",
    AuditEventType.QUOTA_REFUNDED: "Cotă restituită",
    AuditEventType.NOTIFICATION_SENT: "Notificare trimisă",
    AuditEventType.NOTIFICATION_FAILED: "Notificare eșuată",
    AuditEventType.NOTIFICATION_RETRIED: "Notificare retrimisă",
    AuditEventType.RESERVATION_CONFIRMED: "Rezervare confirmată",
    AuditEventType.ACTIVITY_CREATED: "Activitate adăugată",
    AuditEventType.ACTIVITY_UPDATED: "Activitate modificată",
    AuditEventType.ACTIVITY_CANCELLED: "Activitate anulată",
    AuditEventType.FACILITY_REOPENED: "Facilitate redeschisă",
    AuditEventType.USER_ACCESS_CHANGED: "Acces modificat",
    AuditEventType.USER_PROFILE_VIEWED: "Profil consultat",
    AuditEventType.FACILITY_CREATED: "Facilitate adăugată",
    AuditEventType.FACILITY_UPDATED: "Facilitate actualizată",
    AuditEventType.FACILITY_DEACTIVATED: "Facilitate dezactivată",
    AuditEventType.PREFERENCES_UPDATED: "Preferințe actualizate",
    AuditEventType.PAYMENT_SUCCEEDED: "Plată încasată",
    AuditEventType.PAYMENT_FAILED: "Plată refuzată",
    AuditEventType.PAYMENT_REFUNDED: "Plată rambursată",
    AuditEventType.BOOKING_RELEASED_EARLY: "Eliberare anticipată",
    AuditEventType.REPORT_STATUS_CHANGED: "Sesizare actualizată",
}

_CANCELLED_BY = {
    CancellationSource.USER: "Anulată de utilizator",
    CancellationSource.ADMINISTRATOR: "Anulată de administrator",
    CancellationSource.MAINTENANCE: "Anulată din cauza mentenanței",
    CancellationSource.UNIVERSITY_ACTIVITY: "Anulată pentru o activitate USV",
    CancellationSource.SYSTEM: "Anulată automat",
}


def _clip(value: str | None, limit: int) -> str | None:
    """Textul încape în coloană (un motiv lung nu trebuie să blocheze acțiunea)."""
    if value is None:
        return None
    value = value.strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def describe_slot(facility_name: str, start: datetime, end: datetime) -> str:
    """„Teren de fotbal · 08.01.2030, 10:00–11:00”."""
    return f"{facility_name} · {start:%d.%m.%Y, %H:%M}–{end:%H:%M}"


class AuditService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.entries = AuditLogRepository(db)

    # ---------- scriere ----------
    def record(
        self,
        event_type: AuditEventType,
        title: str,
        *,
        actor_id: int | None,
        description: str | None = None,
        result: str | None = None,
        reference: str | None = None,
        target_user_id: int | None = None,
        facility_id: int | None = None,
        incident_id: int | None = None,
        activity_id: int | None = None,
    ) -> AuditLogEntry:
        """Adaugă o intrare în tranzacția curentă (commit-ul îl face apelantul).

        `actor_id` este obligatoriu de transmis (None doar pentru sistem), ca nicio
        acțiune să nu ajungă în jurnal fără autor din neatenție.
        """
        return self.entries.add(
            AuditLogEntry(
                occurred_at=now_local(),
                type=event_type,
                title=_clip(title, 150),
                description=_clip(description, 500),
                result=_clip(result, 150),
                reference=_clip(reference, 50),
                actor_user_id=actor_id,
                target_user_id=target_user_id,
                facility_id=facility_id,
                incident_id=incident_id,
                activity_id=activity_id,
            )
        )

    def booking_confirmed(
        self, booking: Booking, code: str, actor: User, note: str | None = None
    ) -> AuditLogEntry:
        """O rezervare nouă (directă sau din lista de așteptare)."""
        description = describe_slot(
            booking.facility.name, booking.start_time, booking.end_time
        )
        if note:
            description += f" · {note}"
        return self.record(
            AuditEventType.RESERVATION_CONFIRMED,
            "Rezervare confirmată",
            actor_id=actor.id,
            description=description,
            result="Confirmată",
            reference=code,
            target_user_id=booking.user_id,
            facility_id=booking.facility_id,
        )

    def booking_cancelled(
        self,
        booking: Booking,
        code: str,
        actor: User | None,
        *,
        incident_id: int | None = None,
    ) -> AuditLogEntry:
        """O rezervare anulată; `actor` poate fi titularul, un administrator sau
        `None` (sistemul, ex. plata neefectuată la timp).

        `incident_id`: închiderea de mentenanță care a anulat-o (KAN-57).
        """
        description = describe_slot(
            booking.facility.name, booking.start_time, booking.end_time
        )
        if booking.cancel_reason:
            description += f" · Motiv: {booking.cancel_reason}"
        return self.record(
            AuditEventType.BOOKING_CANCELLED,
            "Rezervare anulată",
            actor_id=actor.id if actor else None,
            description=description,
            result=_CANCELLED_BY.get(booking.cancelled_by, "Anulată"),
            reference=code,
            target_user_id=booking.user_id,
            facility_id=booking.facility_id,
            incident_id=incident_id,
        )

    # ---------- citire ----------
    def list_page(
        self, filters: AuditFilters, page: int, page_size: int
    ) -> tuple[list[AuditLogEntry], int]:
        return self.entries.list_page(filters, page, page_size)

    @staticmethod
    def present(entry: AuditLogEntry) -> AuditLogEntryOut:
        """Intrarea în forma din API (autorul cu nume și rol)."""
        actor = entry.actor
        return AuditLogEntryOut(
            id=entry.id,
            occurred_at=entry.occurred_at,
            type=entry.type,
            title=entry.title,
            description=entry.description,
            actor=(
                AuditActor(
                    id=actor.id,
                    name=f"{actor.first_name} {actor.last_name}",
                    role=actor.role,
                )
                if actor
                else None
            ),
            facility_id=entry.facility_id,
            reference=entry.reference,
            result=entry.result,
        )

    def export_csv(self, filters: AuditFilters) -> bytes:
        """Jurnalul ca CSV pentru Excel: UTF-8 cu BOM, separator „;”, fără formule."""
        header = [
            "Data și ora",
            "Tip",
            "Acțiune",
            "Detalii",
            "Rezultat",
            "Referință",
            "Autor",
            "Rol autor",
            "Facilitate (id)",
        ]
        rows = []
        for entry in self.entries.list_all(filters, EXPORT_LIMIT):
            actor = entry.actor
            rows.append(
                [
                    to_api(entry.occurred_at).isoformat(timespec="seconds"),
                    _TYPE_LABELS[entry.type],
                    entry.title,
                    entry.description or "",
                    entry.result or "",
                    entry.reference or "",
                    f"{actor.first_name} {actor.last_name}" if actor else "Sistem",
                    actor.role.value if actor else "",
                    str(entry.facility_id) if entry.facility_id else "",
                ]
            )
        return csv_bytes(header, rows)
