"""KAN-83: raportul de activitate („Rapoarte”) și exportul lui.

- `GET /admin/reports/summary`: rezervările dintr-o perioadă (înregistrate,
  viitoare, finalizate, anulate), distribuția pe facilități și închiderile de
  mentenanță;
- `GET /admin/reports/export`: același raport, ca fișier CSV, XLSX sau PDF.

Doar numere agregate: nicio informație despre persoane. O rezervare intră în
perioadă după ziua în care începe (ora locală); o închidere, la fel.
"""

from datetime import date, datetime, time, timedelta

from sqlalchemy.orm import Session

from app.core.csv_export import csv_bytes
from app.core.exceptions import AppError, NotFoundError
from app.core.time import now_local
from app.models import Facility
from app.repositories.facility_repository import FacilityRepository
from app.repositories.report_repository import BookingCounts, ReportRepository
from app.schemas.report import (
    FacilityReport,
    MaintenanceReport,
    ReportPeriod,
    ReportSummary,
    ReportTotals,
)
from app.services.report_files import report_pdf, report_xlsx

# Cea mai lungă perioadă acceptată (un an), ca o cerere să rămână ieftină.
MAX_PERIOD_DAYS = 366

NOTE = "Date agregate, fără informații personale."

# Tipurile MIME ale fișierelor exportate.
CSV_TYPE = "text/csv; charset=utf-8"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF_TYPE = "application/pdf"


class ReportService:
    def __init__(self, db: Session) -> None:
        self.reports = ReportRepository(db)
        self.facilities = FacilityRepository(db)

    def summary(
        self, date_from: date, date_to: date, facility_id: int | None = None
    ) -> ReportSummary:
        """Raportul pe perioada [date_from, date_to] (zile întregi, ora locală),
        pentru toate facilitățile sau doar pentru una."""
        self._validate_period(date_from, date_to)
        facilities = self._facilities(facility_id)
        start = datetime.combine(date_from, time.min)
        end = datetime.combine(date_to + timedelta(days=1), time.min)
        counts = self.reports.booking_counts(start, end, now_local(), facility_id)

        rows: list[FacilityReport] = []
        for facility in facilities:
            c = counts.get(facility.id, BookingCounts())
            # O facilitate dezactivată apare doar dacă are rezervări în perioadă
            # (sau dacă a fost cerută anume).
            if not facility.is_active and c.total == 0 and facility_id is None:
                continue
            rows.append(
                FacilityReport(
                    facility_id=facility.id,
                    facility_name=facility.name,
                    upcoming=c.upcoming,
                    completed=c.completed,
                    cancelled=c.cancelled,
                    total=c.total,
                )
            )

        maintenance = self.reports.maintenance_counts(start, end, facility_id)
        return ReportSummary(
            period=ReportPeriod(from_date=date_from, to_date=date_to),
            totals=ReportTotals(
                registered=sum(r.total for r in rows),
                upcoming_confirmed=sum(r.upcoming for r in rows),
                completed=sum(r.completed for r in rows),
                cancelled=sum(r.cancelled for r in rows),
            ),
            by_facility=rows,
            maintenance=MaintenanceReport(
                closures=maintenance.closures,
                bookings_cancelled=maintenance.bookings_cancelled,
                quotas_refunded=maintenance.quotas_refunded,
                users_notified=maintenance.users_notified,
            ),
            note=NOTE,
        )

    def export_csv(
        self, date_from: date, date_to: date, facility_id: int | None = None
    ) -> bytes:
        """Raportul ca fișier CSV pentru Excel (UTF-8 cu BOM, „;”, fără formule)."""
        report = self.summary(date_from, date_to, facility_id)
        t, m = report.totals, report.maintenance
        period = f"{date_from:%d.%m.%Y} – {date_to:%d.%m.%Y}"
        rows: list[list[str]] = [
            [],
            ["Facilitate", "Viitoare", "Finalizate", "Anulate", "Total"],
        ]
        rows += [
            [
                r.facility_name,
                str(r.upcoming),
                str(r.completed),
                str(r.cancelled),
                str(r.total),
            ]
            for r in report.by_facility
        ]
        rows += [
            [
                "Total",
                str(t.upcoming_confirmed),
                str(t.completed),
                str(t.cancelled),
                str(t.registered),
            ],
            [],
            [
                "Închideri de mentenanță",
                "Rezervări anulate",
                "Cote restituite",
                "Utilizatori anunțați",
            ],
            [
                str(m.closures),
                str(m.bookings_cancelled),
                str(m.quotas_refunded),
                str(m.users_notified),
            ],
            [],
            [report.note],
        ]
        return csv_bytes(["Raport de activitate", period], rows)

    def export_file(
        self,
        date_from: date,
        date_to: date,
        facility_id: int | None,
        export_format: str,
    ) -> tuple[bytes, str]:
        """Raportul în formatul cerut: (conținut, tipul MIME).
        `csv` (Excel, „;”), `xlsx` (registru Excel) sau `pdf` (document A4)."""
        if export_format == "csv":
            return self.export_csv(date_from, date_to, facility_id), CSV_TYPE
        report = self.summary(date_from, date_to, facility_id)
        label = (
            self._facilities(facility_id)[0].name
            if facility_id
            else "Toate facilitățile"
        )
        if export_format == "xlsx":
            return report_xlsx(report, label), XLSX_TYPE
        return report_pdf(report, label), PDF_TYPE

    @staticmethod
    def _validate_period(date_from: date, date_to: date) -> None:
        """`to` nu poate fi înaintea lui `from`, iar perioada are cel mult un an."""
        if date_to < date_from:
            raise AppError(
                "Data `to` nu poate fi înaintea datei `from`.", code="VALIDATION_ERROR"
            )
        if (date_to - date_from).days + 1 > MAX_PERIOD_DAYS:
            raise AppError(
                f"Perioada poate avea cel mult {MAX_PERIOD_DAYS} de zile.",
                code="VALIDATION_ERROR",
            )

    def _facilities(self, facility_id: int | None) -> list[Facility]:
        """Toate facilitățile sau doar cea cerută (404 dacă nu există)."""
        if facility_id is None:
            return self.facilities.list_all()
        facility = self.facilities.get(facility_id)
        if facility is None:
            raise NotFoundError(f"Facilitatea {facility_id} nu există.")
        return [facility]
