"""Fișierele XLSX și PDF ale raportului de activitate (`GET /admin/reports/export`).

Același conținut ca exportul CSV: perioada, distribuția pe facilități, totalul,
închiderile de mentenanță și încasările, doar numere agregate (fără date personale).

- XLSX: generat cu openpyxl. Textele care încep cu = + - @ primesc „'” în față
  (`safe_cell`), ca Excel să nu le trateze ca formule.
- PDF: generat cu fpdf2, cu fontul DejaVu Sans inclus în proiect
  (`app/assets/fonts`), care are diacriticele românești (ă, â, î, ș, ț).
"""

from decimal import Decimal
from io import BytesIO
from pathlib import Path

from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.core.csv_export import safe_cell
from app.schemas.report import ReportSummary

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
HEADER = ["Facilitate", "Viitoare", "Finalizate", "Anulate", "Total"]
MAINTENANCE_HEADER = [
    "Închideri de mentenanță",
    "Rezervări anulate",
    "Cote restituite",
    "Utilizatori anunțați",
]
REVENUE_HEADER = [
    "Încasat (lei)",
    "Rambursat (lei)",
    "Net (lei)",
    "Plăți la preț redus",
    "Plăți la preț întreg",
]
TITLE = "Raport de activitate"
# Culoarea principală a aplicației (verdele din interfață).
PRIMARY = (21, 94, 89)


def _period(report: ReportSummary) -> str:
    """„01.10.2026 – 31.10.2026”."""
    p = report.period
    return f"{p.from_date:%d.%m.%Y} – {p.to_date:%d.%m.%Y}"


def _rows(report: ReportSummary) -> list[list[str | int]]:
    """Rândurile tabelului pe facilități, cu totalul la final."""
    t = report.totals
    rows: list[list[str | int]] = [
        [r.facility_name, r.upcoming, r.completed, r.cancelled, r.total]
        for r in report.by_facility
    ]
    rows.append(["Total", t.upcoming_confirmed, t.completed, t.cancelled, t.registered])
    return rows


def _maintenance(report: ReportSummary) -> list[int]:
    """Valorile închiderilor de mentenanță, în ordinea din `MAINTENANCE_HEADER`."""
    m = report.maintenance
    return [m.closures, m.bookings_cancelled, m.quotas_refunded, m.users_notified]


def revenue_values(report: ReportSummary) -> list[Decimal | int]:
    """Încasările, în ordinea din `REVENUE_HEADER` (sumele cu 2 zecimale)."""
    r = report.revenue
    return [
        r.collected.amount,
        r.refunded.amount,
        r.net.amount,
        r.reduced_price_bookings,
        r.full_price_bookings,
    ]


def report_xlsx(report: ReportSummary, facility_label: str) -> bytes:
    """Raportul ca registru Excel (o foaie „Raport”), cu numere reale în celule."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Raport"
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="E7F2EF")

    def put(
        row: int, values: list[str | int | Decimal], *, header: bool = False
    ) -> None:
        """Scrie un rând; textele trec prin `safe_cell` (fără formule)."""
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col)
            if isinstance(value, Decimal):
                cell.value = float(value)
                cell.number_format = "0.00"
            else:
                cell.value = safe_cell(value) if isinstance(value, str) else value
            if header:
                cell.font = bold
                cell.fill = head_fill
                cell.alignment = Alignment(wrap_text=True, vertical="center")

    ws.cell(row=1, column=1, value=TITLE).font = Font(bold=True, size=14)
    put(2, ["Perioada", _period(report)])
    put(3, ["Facilitate", safe_cell(facility_label)])
    put(5, HEADER, header=True)
    rows = _rows(report)
    for i, values in enumerate(rows):
        put(6 + i, values)
    total_row = 6 + len(rows) - 1
    for col in range(1, len(HEADER) + 1):
        ws.cell(row=total_row, column=col).font = bold

    start = total_row + 2
    put(start, MAINTENANCE_HEADER, header=True)
    put(start + 1, _maintenance(report))
    put(start + 3, REVENUE_HEADER, header=True)
    put(start + 4, revenue_values(report))
    put(start + 6, [report.note])

    ws.column_dimensions["A"].width = 26
    for letter in "BCDE":
        ws.column_dimensions[letter].width = 18

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def report_pdf(report: ReportSummary, facility_label: str) -> bytes:
    """Raportul ca document PDF (A4), gata de tipărit sau de trimis."""
    pdf = FPDF(orientation="portrait", unit="mm", format="A4")
    pdf.set_title(TITLE)
    pdf.set_author("USV Sport")
    pdf.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    width = pdf.epw  # lățimea utilă a paginii

    pdf.set_font("DejaVu", "B", 9)
    pdf.set_text_color(*PRIMARY)
    pdf.cell(
        width,
        5,
        "USV SPORT · ADMINISTRAREA BAZEI SPORTIVE",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.set_text_color(20, 33, 31)
    pdf.set_font("DejaVu", "B", 18)
    pdf.cell(width, 11, TITLE, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("DejaVu", "", 10)
    pdf.cell(width, 6, f"Perioada: {_period(report)}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(width, 6, f"Facilitate: {facility_label}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    t = report.totals
    pdf.set_font("DejaVu", "B", 12)
    pdf.cell(width, 8, "Indicatori", new_x="LMARGIN", new_y="NEXT")
    indicators = [
        ("Rezervări înregistrate", t.registered),
        ("Viitoare confirmate", t.upcoming_confirmed),
        ("Finalizate", t.completed),
        ("Anulate", t.cancelled),
    ]
    box = width / len(indicators)
    pdf.set_font("DejaVu", "", 9)
    for label, _ in indicators:
        pdf.cell(box, 6, label, border="LTR")
    pdf.ln()
    pdf.set_font("DejaVu", "B", 16)
    pdf.set_text_color(*PRIMARY)
    for _, value in indicators:
        pdf.cell(box, 10, str(value), border="LBR")
    pdf.ln(14)
    pdf.set_text_color(20, 33, 31)

    pdf.set_font("DejaVu", "B", 12)
    pdf.cell(width, 8, "Rezervări pe facilitate", new_x="LMARGIN", new_y="NEXT")
    first = width * 0.36
    other = (width - first) / (len(HEADER) - 1)
    widths = [first] + [other] * (len(HEADER) - 1)
    pdf.set_font("DejaVu", "B", 9)
    pdf.set_fill_color(231, 242, 239)
    for w, title in zip(widths, HEADER, strict=True):
        pdf.cell(w, 8, title, border=1, fill=True)
    pdf.ln()
    rows = _rows(report)
    for i, values in enumerate(rows):
        pdf.set_font("DejaVu", "B" if i == len(rows) - 1 else "", 9)
        for w, value in zip(widths, values, strict=True):
            pdf.cell(
                w, 7, str(value), border=1, align="L" if isinstance(value, str) else "R"
            )
        pdf.ln()
    pdf.ln(6)

    pdf.set_font("DejaVu", "B", 12)
    pdf.cell(width, 8, "Mentenanță", new_x="LMARGIN", new_y="NEXT")
    col = width / len(MAINTENANCE_HEADER)
    pdf.set_font("DejaVu", "B", 9)
    for title in MAINTENANCE_HEADER:
        pdf.cell(col, 8, title, border=1, fill=True)
    pdf.ln()
    pdf.set_font("DejaVu", "", 9)
    for value in _maintenance(report):
        pdf.cell(col, 7, str(value), border=1, align="R")
    pdf.ln(12)

    pdf.set_font("DejaVu", "B", 12)
    pdf.cell(width, 8, "Încasări", new_x="LMARGIN", new_y="NEXT")
    col = width / len(REVENUE_HEADER)
    pdf.set_font("DejaVu", "B", 9)
    for title in REVENUE_HEADER:
        pdf.cell(col, 8, title, border=1, fill=True)
    pdf.ln()
    pdf.set_font("DejaVu", "", 9)
    for value in revenue_values(report):
        text = f"{value:.2f}" if isinstance(value, Decimal) else str(value)
        pdf.cell(col, 7, text, border=1, align="R")
    pdf.ln(12)

    pdf.set_font("DejaVu", "", 8)
    pdf.set_text_color(100, 116, 112)
    pdf.multi_cell(width, 5, report.note)
    return bytes(pdf.output())
