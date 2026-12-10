"""Fișierele XLSX și PDF ale exportului de plăți (`GET /admin/payments/export`).

Același conținut ca exportul CSV: un rând pe plată și totalurile (încasat,
rambursat, net). Sumele rămân numere în Excel (format „0,00”). Textele care încep
cu = + - @ primesc „'” în față (`safe_cell`), ca Excel să nu le trateze ca formule.
PDF-ul folosește fontul DejaVu Sans din proiect (are diacriticele românești).
"""

from decimal import Decimal
from io import BytesIO

from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.core.csv_export import safe_cell
from app.services.report_files import FONTS, PRIMARY

TITLE = "Plăți"


def _totals(collected: Decimal, refunded: Decimal) -> list[tuple[str, Decimal]]:
    return [
        ("Încasat (lei)", collected),
        ("Rambursat (lei)", refunded),
        ("Net (lei)", collected - refunded),
    ]


def payments_xlsx(
    header: list[str],
    rows: list[list],
    period: str,
    collected: Decimal,
    refunded: Decimal,
) -> bytes:
    """Plățile ca registru Excel (o foaie „Plăți”)."""
    wb = Workbook()
    ws = wb.active
    ws.title = TITLE
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="E7F2EF")

    def put(row: int, values: list, *, header_row: bool = False) -> None:
        """Scrie un rând: textele prin `safe_cell`, sumele ca numere cu 2 zecimale."""
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col)
            if isinstance(value, Decimal):
                cell.value = float(value)
                cell.number_format = "0.00"
            else:
                cell.value = safe_cell(value) if isinstance(value, str) else value
            if header_row:
                cell.font = bold
                cell.fill = head_fill
                cell.alignment = Alignment(wrap_text=True, vertical="center")

    ws.cell(row=1, column=1, value=TITLE).font = Font(bold=True, size=14)
    put(2, ["Perioada", period])
    put(4, header, header_row=True)
    for i, values in enumerate(rows):
        put(5 + i, values)
    start = 5 + len(rows) + 1
    for i, (label, value) in enumerate(_totals(collected, refunded)):
        put(start + i, [label, value])
        ws.cell(row=start + i, column=1).font = bold

    widths = [16, 15, 24, 18, 22, 13, 12, 14, 18, 15]
    for i, width in enumerate(widths):
        ws.column_dimensions[chr(ord("A") + i)].width = width
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def payments_pdf(
    header: list[str],
    rows: list[list],
    period: str,
    collected: Decimal,
    refunded: Decimal,
) -> bytes:
    """Plățile ca document PDF (A4 orizontal)."""
    pdf = FPDF(orientation="landscape", unit="mm", format="A4")
    pdf.set_title(TITLE)
    pdf.set_author("USV Sport")
    pdf.add_font("DejaVu", "", str(FONTS / "DejaVuSans.ttf"))
    pdf.add_font("DejaVu", "B", str(FONTS / "DejaVuSans-Bold.ttf"))
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    width = pdf.epw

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
    pdf.cell(width, 6, f"Perioada: {period}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    ratios = [0.10, 0.10, 0.14, 0.11, 0.13, 0.08, 0.07, 0.09, 0.10, 0.08]
    widths = [width * r for r in ratios]
    pdf.set_font("DejaVu", "B", 7)
    pdf.set_fill_color(231, 242, 239)
    for w, title in zip(widths, header, strict=True):
        pdf.cell(w, 8, title, border=1, fill=True)
    pdf.ln()
    pdf.set_font("DejaVu", "", 7)
    for values in rows:
        for w, value in zip(widths, values, strict=True):
            is_money = isinstance(value, Decimal)
            text = f"{value:.2f}" if is_money else str(value)
            # Textele prea lungi se taie, ca rândul să încapă în celulă.
            while pdf.get_string_width(text) > w - 2 and len(text) > 1:
                text = text[:-2] + "…"
            pdf.cell(w, 6, text, border=1, align="R" if is_money else "L")
        pdf.ln()
    if not rows:
        pdf.cell(width, 8, "Nicio plată în perioada aleasă.", border=1)
        pdf.ln()
    pdf.ln(5)

    pdf.set_font("DejaVu", "B", 10)
    for label, value in _totals(collected, refunded):
        pdf.cell(50, 7, label, border=1)
        pdf.cell(30, 7, f"{value:.2f}", border=1, align="R")
        pdf.ln()
    return bytes(pdf.output())
