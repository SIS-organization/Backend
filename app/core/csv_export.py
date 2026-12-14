"""Fișiere CSV pentru Excel, comune exporturilor de administrare.

- UTF-8 cu BOM, ca Excel să citească diacriticele;
- separator „;” (Excel în limba română folosește virgula pentru zecimale);
- fără formule: o celulă care începe cu = + - @ (sau tab / CR) primește un `'`
  în față, ca Excel să nu o execute (atac „CSV injection”).
"""

import csv
import io
from collections.abc import Iterable


def safe_cell(value: str) -> str:
    """Celulă CSV fără formule: Excel ar executa un text care începe cu = + - @."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def csv_bytes(header: list[str], rows: Iterable[list[str]]) -> bytes:
    """Antetul și rândurile ca fișier CSV pentru Excel."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe_cell(cell) for cell in row])
    return ("﻿" + buffer.getvalue()).encode("utf-8")
