"""Căutarea „după nume sau cod” din listele de administrare.

Căutarea nu ține cont de litere mari și nici de diacritice: „radu” găsește
„Radu Ionescu”, „stefan” găsește „Ștefan”. Textul căutat este curățat în Python,
iar coloana în SQL (`translate` + `lower`), cu aceeași corespondență.
Caracterele speciale din LIKE (`%`, `_`, `\\`) sunt escapate: textul căutat nu
poate deveni un tipar.
"""

import unicodedata

from sqlalchemy import ColumnElement, func

# Literele cu diacritice întâlnite în nume și echivalentul lor simplu.
_ACCENTED = "ĂÂÎȘŞȚŢăâîșşțţÁÉÍÓÚÖÜáéíóúöü"
_PLAIN = "AAISSTTaaisstt" + "AEIOUOUaeiouou"

# Cel mai lung text căutat acceptat.
SEARCH_MAX = 100


def normalize(text: str) -> str:
    """Litere mici, fără diacritice și fără spațiile de la capete."""
    decomposed = unicodedata.normalize("NFD", text.strip())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return plain.lower()


def like_pattern(text: str) -> str:
    """Tiparul LIKE „conține textul” (cu `\\` ca escape)."""
    escaped = (
        normalize(text).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    )
    return f"%{escaped}%"


def searchable(column: ColumnElement) -> ColumnElement:
    """Coloana pregătită pentru comparația cu `like_pattern` (fără diacritice)."""
    return func.lower(func.translate(column, _ACCENTED, _PLAIN))
