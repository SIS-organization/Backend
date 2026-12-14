"""Importăm toate modelele, ca SQLAlchemy să le cunoască."""

from app.models.admin_preferences import AdminPreferences
from app.models.audit_log import AuditLogEntry
from app.models.auth_session import AuthSession
from app.models.blocked_slot import BlockedSlot
from app.models.booking import Booking
from app.models.enums import (
    AccessStatus,
    ActivityStatus,
    ActivityType,
    AuditEventType,
    BlockReason,
    BookingStatus,
    CancellationSource,
    DeliveryStatus,
    FacilityType,
    IncidentStatus,
    IncidentType,
    NotificationCategory,
    PaymentStatus,
    PriceTier,
    RecurrenceFrequency,
    RefundStatus,
    ReportStatus,
    UserRole,
    WaitlistStatus,
)
from app.models.facility import Facility
from app.models.facility_feedback import FacilityRating, FacilityReport
from app.models.incident import Incident
from app.models.monthly_report import MonthlyReportEmail
from app.models.notification import Notification
from app.models.notification_delivery import NotificationDelivery
from app.models.notification_preferences import NotificationPreferences
from app.models.payment import Payment, Refund
from app.models.push_device import PushDevice
from app.models.university_activity import UniversityActivity
from app.models.user import User
from app.models.waitlist_entry import WaitlistEntry

__all__ = [
    "AccessStatus",
    "AdminPreferences",
    "ActivityStatus",
    "ActivityType",
    "AuditEventType",
    "AuditLogEntry",
    "AuthSession",
    "BlockReason",
    "BlockedSlot",
    "Booking",
    "BookingStatus",
    "CancellationSource",
    "DeliveryStatus",
    "Facility",
    "FacilityRating",
    "FacilityReport",
    "FacilityType",
    "Incident",
    "IncidentStatus",
    "IncidentType",
    "MonthlyReportEmail",
    "Notification",
    "NotificationCategory",
    "NotificationDelivery",
    "NotificationPreferences",
    "Payment",
    "PushDevice",
    "PaymentStatus",
    "PriceTier",
    "RecurrenceFrequency",
    "Refund",
    "RefundStatus",
    "ReportStatus",
    "UniversityActivity",
    "User",
    "UserRole",
    "WaitlistEntry",
    "WaitlistStatus",
]
