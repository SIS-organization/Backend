"""Tipurile enumerate (aceleași valori ca tipurile din PostgreSQL)."""

import enum

from sqlalchemy import Enum as SAEnum


class AccessStatus(str, enum.Enum):
    """Starea accesului unui cont (KAN-81)."""

    ACTIVE = "active"
    SUSPENDED = "suspended"  # blocat de un administrator
    UNVERIFIED = "unverified"  # cont extern cu e-mailul neconfirmat


class UserRole(str, enum.Enum):
    """Rolul unui utilizator."""

    STUDENT = "student"
    PROFESSOR = "professor"
    EXTERNAL = "external"
    ADMINISTRATOR = "administrator"


class FacilityType(str, enum.Enum):
    """Tipul unei facilități."""

    FOOTBALL_FIELD = "football_field"
    GYM = "gym"
    SWIMMING_POOL = "swimming_pool"
    SPORTS_HALL = "sports_hall"


class BookingStatus(str, enum.Enum):
    """Starea unei rezervări."""

    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class CancellationSource(str, enum.Enum):
    """Cine a anulat rezervarea."""

    USER = "user"
    ADMINISTRATOR = "administrator"
    MAINTENANCE = "maintenance"
    UNIVERSITY_ACTIVITY = "university_activity"
    SYSTEM = "system"


class WaitlistStatus(str, enum.Enum):
    """Starea unei intrări pe lista de așteptare."""

    ACTIVE = "active"  # așteaptă să se elibereze un loc
    OFFERED = "offered"  # a primit oferta și trebuie să răspundă
    FULFILLED = "fulfilled"  # a acceptat: rezervarea a fost creată / mutată
    DECLINED = "declined"  # a refuzat oferta („Păstrez ora")
    EXPIRED = "expired"  # oferta sau intervalul au expirat
    CANCELLED = "cancelled"  # a ieșit de pe listă


class NotificationCategory(str, enum.Enum):
    """Categoria unei notificări (ca în Swagger)."""

    BOOKING_CONFIRMATION = "booking_confirmation"
    REMINDER = "reminder"
    CANCELLATION = "cancellation"
    WAITLIST_OFFER = "waitlist_offer"
    UNIVERSITY_ACTIVITY = "university_activity"
    MAINTENANCE = "maintenance"
    INCIDENT_URGENT = "incident_urgent"
    REOPENING = "reopening"
    # Plățile: chitanța, rambursarea și plata neefectuată la timp.
    PAYMENT_RECEIPT = "payment_receipt"
    PAYMENT_REFUND = "payment_refund"
    PAYMENT_EXPIRED = "payment_expired"
    # KAN-109: o sesizare a utilizatorului și-a schimbat starea.
    REPORT_UPDATE = "report_update"
    # Doar pentru administratori (clopoțelul din administrare, migrarea 0005): o
    # sesizare nouă și o alertă către un utilizator care nu a putut fi livrată.
    FACILITY_REPORT_NEW = "facility_report_new"
    DELIVERY_FAILED = "delivery_failed"


# Categoriile care ajung doar la administratori (în clopoțel). Nu apar în matricea
# „Categorie × Canal” din preferințele de notificare ale utilizatorilor.
ADMIN_ONLY_CATEGORIES = frozenset(
    {NotificationCategory.FACILITY_REPORT_NEW, NotificationCategory.DELIVERY_FAILED}
)


class BlockReason(str, enum.Enum):
    """Motivul unei blocări de interval."""

    UNIVERSITY_COURSE = "university_course"
    UNIVERSITY_EVENT = "university_event"
    MAINTENANCE = "maintenance"
    REPAIR = "repair"
    CLEANING = "cleaning"
    OTHER = "other"


class ActivityType(str, enum.Enum):
    """Tipul unei activități a universității (Swagger: ActivityType)."""

    COURSE = "course"
    EVENT = "event"


class ActivityStatus(str, enum.Enum):
    """Starea unei activități: publicată (blochează intervalele) sau anulată."""

    PUBLISHED = "published"
    CANCELLED = "cancelled"


class RecurrenceFrequency(str, enum.Enum):
    """Cât de des se repetă o activitate (Swagger: Recurrence.frequency)."""

    NONE = "none"  # o singură dată
    WEEKLY = "weekly"  # săptămânal, până la `recurrence_until`


class IncidentType(str, enum.Enum):
    """Tipul unei închideri de mentenanță (Swagger: IncidentType)."""

    URGENT_CLEANING = "urgent_cleaning"
    SCHEDULED_CLEANING = "scheduled_cleaning"
    REPAIR = "repair"
    EQUIPMENT_FAILURE = "equipment_failure"
    MAINTENANCE = "maintenance"


class IncidentStatus(str, enum.Enum):
    """Starea unui incident (Swagger: IncidentStatus)."""

    ACTIVE = "active"  # facilitatea este blocată pe perioadă
    REOPENED_EARLY = "reopened_early"  # deblocare anticipată (KAN-58)
    CLOSED = "closed"  # perioada s-a încheiat


class DeliveryStatus(str, enum.Enum):
    """Starea livrării unei alerte pe un canal extern (KAN-84; DeliveryStatus)."""

    QUEUED = "queued"  # în coadă, încă netrimisă
    SENT = "sent"  # predată furnizorului (SMS / e-mail / push)
    DELIVERED = "delivered"  # furnizorul a confirmat primirea
    RETRYING = "retrying"  # o încercare a eșuat; urmează reîncercarea automată
    FAILED = "failed"  # toate încercările automate au eșuat


class AuditEventType(str, enum.Enum):
    """Tipul unei intrări din jurnalul de acțiuni (Swagger: AuditEventType)."""

    MAINTENANCE_CLOSURE = "maintenance_closure"
    BOOKING_CANCELLED = "booking_cancelled"
    QUOTA_REFUNDED = "quota_refunded"
    NOTIFICATION_SENT = "notification_sent"
    NOTIFICATION_FAILED = "notification_failed"
    NOTIFICATION_RETRIED = "notification_retried"
    RESERVATION_CONFIRMED = "reservation_confirmed"
    ACTIVITY_CREATED = "activity_created"
    ACTIVITY_UPDATED = "activity_updated"
    ACTIVITY_CANCELLED = "activity_cancelled"
    FACILITY_REOPENED = "facility_reopened"
    USER_ACCESS_CHANGED = "user_access_changed"
    USER_PROFILE_VIEWED = "user_profile_viewed"
    # KAN-82: administrarea facilităților (valori noi față de Swagger).
    FACILITY_CREATED = "facility_created"
    FACILITY_UPDATED = "facility_updated"
    FACILITY_DEACTIVATED = "facility_deactivated"
    # KAN-83: preferințele contului de administrator (valoare nouă față de Swagger).
    PREFERENCES_UPDATED = "preferences_updated"
    # Plățile: plată reușită, eșuată și rambursare.
    PAYMENT_SUCCEEDED = "payment_succeeded"
    PAYMENT_FAILED = "payment_failed"
    PAYMENT_REFUNDED = "payment_refunded"
    # KAN-40: eliberarea anticipată a restului unei rezervări.
    BOOKING_RELEASED_EARLY = "booking_released_early"
    # KAN-109: administratorul a schimbat starea unei sesizări.
    REPORT_STATUS_CHANGED = "report_status_changed"


class PriceTier(str, enum.Enum):
    """Tariful unei rezervări (Swagger: PriceTier)."""

    REDUCED = "reduced"  # una dintre cele 4 rezervări ale lunii la preț redus
    FULL = "full"  # preț întreg


class PaymentStatus(str, enum.Enum):
    """Starea unei plăți (Swagger: PaymentStatus)."""

    PENDING = "pending"  # așteaptă plata
    SUCCEEDED = "succeeded"  # plătită
    FAILED = "failed"  # card refuzat (se poate încerca din nou până la expirare)
    EXPIRED = "expired"  # neplătită la timp
    CANCELLED = "cancelled"  # rezervarea a fost anulată înainte de plată
    REFUNDED = "refunded"  # rambursată integral


class RefundStatus(str, enum.Enum):
    """Starea unei rambursări."""

    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ReportStatus(str, enum.Enum):
    """Starea unei sesizări (KAN-107)."""

    NEW = "new"  # trimisă, nevăzută încă
    IN_PROGRESS = "in_progress"  # administratorul se ocupă de ea
    RESOLVED = "resolved"


def pg_enum(enum_class: type[enum.Enum], name: str) -> SAEnum:
    """Leagă o clasă Enum de tipul enumerat existent în PostgreSQL.

    `create_type=False`: tipul este creat de schema.sql, nu de SQLAlchemy.
    """
    return SAEnum(
        enum_class,
        name=name,
        values_callable=lambda members: [member.value for member in members],
        create_type=False,
    )
