"""KAN-113: raportul lunar trimis pe e-mail administratorilor.

În prima zi a fiecărei luni, procesul din fundal trimite fiecărui administrator
activ raportul de activitate al lunii trecute (același raport ca
`GET /admin/reports/export?format=pdf`), ca fișier PDF atașat, cu un scurt
rezumat în e-mail. Toți administratorii activi îl primesc, fără să trebuiască
să aleagă asta.

Siguranța trimiterii:
  * fiecare (lună, administrator) are un rând în `monthly_report_emails`
    (UNIQUE), deci raportul pleacă o singură dată, oricât de des rulează
    procesul (la fiecare câteva secunde) și oricâte procese ar rula;
  * dacă serverul de e-mail nu răspunde, trimiterea se reîncearcă automat (ca
    notificările: după 1, 5, 15, 60 de minute), până la NOTIFICATION_MAX_ATTEMPTS;
  * dacă aplicația a fost oprită pe 1, raportul pleacă în primele
    `CATCH_UP_DAYS` zile ale lunii, la prima pornire.
"""

import calendar
import logging
from datetime import date, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.time import now_local
from app.models import (
    AccessStatus,
    DeliveryStatus,
    MonthlyReportEmail,
    User,
    UserRole,
)
from app.services.email_templates import build_monthly_report_email
from app.services.notification_delivery_service import retry_delay
from app.services.notification_senders import DeliveryError, send_email
from app.services.payment_service import lei
from app.services.report_service import ReportService

logger = logging.getLogger(__name__)

# Raportul lunii trecute se mai trimite în primele zile, dacă aplicația a fost
# oprită pe 1 (după aceea, nu: ar ajunge cu mult întârziere).
CATCH_UP_DAYS = 3
BATCH = 20
MONTHS = [
    "ianuarie",
    "februarie",
    "martie",
    "aprilie",
    "mai",
    "iunie",
    "iulie",
    "august",
    "septembrie",
    "octombrie",
    "noiembrie",
    "decembrie",
]
_DUE = (DeliveryStatus.QUEUED, DeliveryStatus.RETRYING)


def previous_month(today: date) -> date:
    """Prima zi a lunii dinaintea lui `today`."""
    last_day = today.replace(day=1) - timedelta(days=1)
    return last_day.replace(day=1)


def month_end(first: date) -> date:
    """Ultima zi a lunii care începe la `first`."""
    return first.replace(day=calendar.monthrange(first.year, first.month)[1])


def month_label(first: date) -> str:
    """„noiembrie 2026”."""
    return f"{MONTHS[first.month - 1]} {first.year}"


class MonthlyReportService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.settings = get_settings()
        self._pdfs: dict[date, tuple[bytes, list[str]]] = {}

    # ---------- procesul din fundal ----------
    def send_due(self) -> int:
        """Un pas al procesului din fundal: în primele zile ale lunii pune în
        coadă raportul lunii trecute pentru fiecare administrator activ, apoi
        trimite ce este de trimis. Întoarce câte trimiteri a încercat."""
        now = now_local()
        if now.day <= CATCH_UP_DAYS:
            self._enqueue(previous_month(now.date()), now)
        return self._process(now)

    def _enqueue(self, period: date, now: datetime) -> None:
        """Câte un rând (lună, administrator) pentru administratorii activi; cele
        existente rămân neschimbate (ON CONFLICT DO NOTHING)."""
        admins = self.db.scalars(
            select(User.id).where(
                User.role == UserRole.ADMINISTRATOR,
                User.access_status == AccessStatus.ACTIVE,
            )
        ).all()
        if not admins:
            return
        self.db.execute(
            insert(MonthlyReportEmail)
            .values(
                [
                    {"period_start": period, "admin_user_id": admin, "attempts": 0}
                    for admin in admins
                ]
            )
            .on_conflict_do_nothing(constraint="uq_monthly_reports_period_admin")
        )
        self.db.commit()

    def _process(self, now: datetime) -> int:
        """Trimite rapoartele scadente (blocate cu SKIP LOCKED, ca două procese
        să nu trimită același raport)."""
        due = self.db.scalars(
            select(MonthlyReportEmail)
            .where(
                MonthlyReportEmail.status.in_(_DUE),
                or_(
                    MonthlyReportEmail.next_attempt_at.is_(None),
                    MonthlyReportEmail.next_attempt_at <= now,
                ),
            )
            .order_by(MonthlyReportEmail.id)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        ).all()
        for item in due:
            self._send(item, now)
        self.db.commit()
        return len(due)

    def _send(self, item: MonthlyReportEmail, now: datetime) -> None:
        """O trimitere: reușită → `sent`; eroare → reîncercare sau `failed`."""
        item.attempts += 1
        admin = item.admin
        if admin.role != UserRole.ADMINISTRATOR or (
            admin.access_status != AccessStatus.ACTIVE
        ):
            item.status, item.next_attempt_at = DeliveryStatus.FAILED, None
            item.last_error = "Contul nu mai este un administrator activ."
            return
        try:
            self._deliver(admin, item.period_start)
        except DeliveryError as error:
            item.last_error = str(error)[:300]
            if item.attempts >= self.settings.notification_max_attempts:
                item.status, item.next_attempt_at = DeliveryStatus.FAILED, None
            else:
                item.status = DeliveryStatus.RETRYING
                item.next_attempt_at = now + retry_delay(item.attempts)
            logger.warning(
                "Raportul lunar nu a putut fi trimis.",
                extra={"adminId": admin.id, "attempts": item.attempts},
            )
            return
        item.status, item.sent_at = DeliveryStatus.SENT, now
        item.next_attempt_at = item.last_error = None

    # ---------- trimiterea imediată (pentru verificare) ----------
    def send_now(self, admin: User, period: date) -> tuple[str, bool]:
        """Trimite acum raportul lunii `period` administratorului care cere (fără
        să schimbe trimiterile programate). Întoarce (adresa, trimis prin SMTP)."""
        try:
            sent = self._deliver(admin, period)
        except DeliveryError as error:
            raise AppError(
                f"Raportul nu a putut fi trimis: {error}",
                code="EMAIL_NOT_SENT",
                status_code=503,
                title="Service Unavailable",
            ) from error
        return admin.email, sent

    def history(self, limit: int = 100) -> list[MonthlyReportEmail]:
        """Trimiterile programate, cele mai noi primele (pentru administratori)."""
        return list(
            self.db.scalars(
                select(MonthlyReportEmail)
                .options(joinedload(MonthlyReportEmail.admin))
                .order_by(MonthlyReportEmail.period_start.desc(), MonthlyReportEmail.id)
                .limit(limit)
            )
        )

    # ---------- conținutul ----------
    def _deliver(self, admin: User, period: date) -> bool:
        """Construiește și trimite e-mailul (cu PDF-ul); `DeliveryError` la eșec."""
        if not (admin.email or "").strip():
            raise DeliveryError("Administratorul nu are o adresă de e-mail.")
        pdf, lines = self._report(period)
        message = build_monthly_report_email(
            admin,
            self.settings,
            month_label(period),
            lines,
            pdf,
            f"raport-activitate-{period:%Y-%m}.pdf",
        )
        return send_email(message)

    def _report(self, period: date) -> tuple[bytes, list[str]]:
        """PDF-ul și rezumatul lunii (o singură dată pe rundă, pentru toți)."""
        if period not in self._pdfs:
            service = ReportService(self.db)
            end = month_end(period)
            pdf, _ = service.export_file(period, end, None, "pdf")
            report = service.summary(period, end)
            t, r = report.totals, report.revenue
            lines = [
                f"Rezervări înregistrate: {t.registered} (finalizate: {t.completed}, "
                f"anulate: {t.cancelled}).",
                f"Închideri de mentenanță: {report.maintenance.closures}.",
                f"Încasări nete: {lei(r.net.amount)} (încasat {lei(r.collected.amount)}"
                f", rambursat {lei(r.refunded.amount)}).",
            ]
            self._pdfs[period] = (pdf, lines)
        return self._pdfs[period]
