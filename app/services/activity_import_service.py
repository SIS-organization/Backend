"""KAN-106: importul orarului universitar dintr-un fișier CSV.

Administratorul încarcă orarul semestrului (cursuri și evenimente) dintr-un
fișier CSV, îl verifică (previzualizare, fără nicio modificare), apoi îl
importă. Fiecare rând devine o activitate USV, cu aceleași reguli ca la
adăugarea manuală (`ActivityService`): ore fixe în programul facilității,
repetare săptămânală de cel mult 26 de săptămâni, fără suprapuneri cu alte
activități sau cu mentenanța.

Formatul fișierului (antet obligatoriu, separator `;` sau `,`, UTF-8 sau
Windows-1250, ca la exportul din Excel):

    nume;tip;facilitate;organizator;data;ora_inceput;ora_sfarsit;
        repetare;pana_la;mesaj_calendar          (pe același rând)
    Curs baschet;curs;Sală de sport;FEFS;2030-01-14;10:00;12:00;
        saptamanal;2030-05-27;

  (exemplu complet: database/exemple/orar_exemplu.csv)

  * tip: `curs` / `eveniment` (sau `course` / `event`);
  * facilitate: id-ul sau numele (fără să conteze literele mari sau diacriticele);
  * data: `AAAA-LL-ZZ` sau `ZZ.LL.AAAA`; orele: `HH:MM`;
  * repetare: gol / `o data` (o singură dată) sau `saptamanal` (cu `pana_la`);
  * ultimele trei coloane sunt opționale.

Importul este „totul sau nimic”: dacă un rând are erori, nu se importă nimic;
toate activitățile se creează într-o singură tranzacție.
"""

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time

from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, UnprocessableError
from app.models import ActivityType, Facility, RecurrenceFrequency, User
from app.repositories.facility_repository import FacilityRepository
from app.schemas.activity import ActivityCreate, Recurrence
from app.schemas.activity_import import (
    ImportPreviewOut,
    ImportResultOut,
    ImportRowOut,
)
from app.schemas.payment import money
from app.services.activity_service import ActivityService
from app.services.payment_service import PaymentService

MAX_BYTES = 512 * 1024  # un orar de semestru are câțiva KB
MAX_ROWS = 500
REQUIRED_COLUMNS = (
    "nume",
    "tip",
    "facilitate",
    "organizator",
    "data",
    "ora_inceput",
    "ora_sfarsit",
)
OPTIONAL_COLUMNS = ("repetare", "pana_la", "mesaj_calendar")
IMPORT_NOTE = " · import CSV"

_TYPES = {
    "curs": ActivityType.COURSE,
    "course": ActivityType.COURSE,
    "eveniment": ActivityType.EVENT,
    "event": ActivityType.EVENT,
}
_RECURRENCE = {
    "": RecurrenceFrequency.NONE,
    "o_data": RecurrenceFrequency.NONE,
    "odata": RecurrenceFrequency.NONE,
    "o_singura_data": RecurrenceFrequency.NONE,
    "none": RecurrenceFrequency.NONE,
    "nu": RecurrenceFrequency.NONE,
    "saptamanal": RecurrenceFrequency.WEEKLY,
    "weekly": RecurrenceFrequency.WEEKLY,
}
_TIME = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def normalize(text: str) -> str:
    """Text comparabil: fără diacritice, cu litere mici, cu `_` în loc de spații."""
    plain = unicodedata.normalize("NFKD", text.strip())
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return re.sub(r"[\s\-]+", "_", plain.lower())


def decode(data: bytes) -> str:
    """Conținutul fișierului ca text: UTF-8 (cu sau fără BOM), altfel
    Windows-1250 (exportul CSV din Excel în română)."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1250", errors="replace")


@dataclass
class ParsedRow:
    """Un rând citit din fișier: activitatea (dacă datele sunt corecte) sau erorile."""

    line: int
    name: str | None = None
    body: ActivityCreate | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class CheckedRow:
    """Un rând după verificarea cu baza de date."""

    parsed: ParsedRow
    out: ImportRowOut
    booking_ids: set[int] = field(default_factory=set)


class ActivityImportService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.activities = ActivityService(db)
        self.facilities = FacilityRepository(db)

    # ---------- previzualizare ----------
    def preview(self, data: bytes) -> ImportPreviewOut:
        """Verifică fiecare rând, fără să modifice nimic."""
        checked = self._check_all(self._parse(data))
        return self._summary(checked)

    # ---------- import ----------
    def import_file(
        self, admin: User, data: bytes, resolve_conflicts: bool
    ) -> ImportResultOut:
        """Creează toate activitățile din fișier, într-o singură tranzacție.

        Rânduri cu erori → 422 IMPORT_HAS_ERRORS (nu se importă nimic);
        rezervări suprapuse fără `resolveConflicts` → 409
        ACTIVITY_CONFLICTS_WITH_BOOKINGS; cu `resolveConflicts=true` ele sunt
        anulate (cu notificare și rambursare), ca la adăugarea manuală.
        """
        checked = self._check_all(self._parse(data))
        summary = self._summary(checked)
        if summary.error_rows:
            raise UnprocessableError(
                f"{summary.error_rows} rânduri au erori. Corectează fișierul "
                "(vezi previzualizarea) și încarcă-l din nou.",
                code="IMPORT_HAS_ERRORS",
                extensions={
                    "errorRows": summary.error_rows,
                    "rows": [
                        {"row": row.row, "errors": row.errors}
                        for row in summary.rows
                        if row.status == "error"
                    ][:50],
                },
            )
        if summary.affected_bookings and not resolve_conflicts:
            raise ConflictError(
                f"Orarul se suprapune cu {summary.affected_bookings} rezervări. "
                "Revizuiește-le (previzualizare), apoi retrimite cu "
                "resolveConflicts=true.",
                code="ACTIVITY_CONFLICTS_WITH_BOOKINGS",
                extensions={"affectedBookings": summary.affected_bookings},
            )

        created = []
        try:
            for row in checked:
                body = row.parsed.body.model_copy(
                    update={"resolve_conflicts": resolve_conflicts}
                )
                created.append(
                    self.activities.create_without_commit(admin, body, IMPORT_NOTE)
                )
        except AppError:
            # De ex. o rezervare făcută între verificare și import: nu rămâne
            # nimic importat pe jumătate.
            self.db.rollback()
            raise
        self.db.commit()
        return ImportResultOut(
            created=len(created),
            cancelled_bookings=summary.affected_bookings,
            activities=[ActivityService.present(a) for a in created],
        )

    # ---------- citirea fișierului ----------
    def _parse(self, data: bytes) -> list[ParsedRow]:
        """Rândurile fișierului, cu datele validate (fără baza de date)."""
        if len(data) > MAX_BYTES:
            raise AppError(
                f"Fișierul este prea mare (cel mult {MAX_BYTES // 1024} KB).",
                code="FILE_TOO_LARGE",
                status_code=413,
                title="Payload Too Large",
            )
        text = decode(data)
        lines = text.splitlines()
        if not lines or not lines[0].strip():
            raise UnprocessableError("Fișierul este gol.", code="EMPTY_FILE")
        delimiter = ";" if lines[0].count(";") >= lines[0].count(",") else ","
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        header = [normalize(name) for name in next(reader)]
        missing = [name for name in REQUIRED_COLUMNS if name not in header]
        if missing:
            raise UnprocessableError(
                "Lipsesc coloanele: " + ", ".join(missing) + ". Antetul trebuie să "
                "conțină: " + ", ".join(REQUIRED_COLUMNS + OPTIONAL_COLUMNS) + ".",
                code="INVALID_CSV_HEADER",
                extensions={"missingColumns": missing},
            )

        facilities = self.facilities.list_all()
        rows: list[ParsedRow] = []
        for values in reader:
            if not any(value.strip() for value in values):
                continue  # rândurile goale se sar
            if len(rows) == MAX_ROWS:
                raise UnprocessableError(
                    f"Fișierul are prea multe rânduri (cel mult {MAX_ROWS}).",
                    code="TOO_MANY_ROWS",
                )
            record = {
                name: (values[i].strip() if i < len(values) else "")
                for i, name in enumerate(header)
            }
            rows.append(self._parse_row(reader.line_num, record, facilities))
        if not rows:
            raise UnprocessableError(
                "Fișierul nu are niciun rând de date.", code="EMPTY_FILE"
            )
        return rows

    @staticmethod
    def _parse_row(
        line: int, record: dict[str, str], facilities: list[Facility]
    ) -> ParsedRow:
        """Un rând → `ActivityCreate`, sau lista de erori (în română)."""
        row = ParsedRow(line=line, name=record["nume"] or None)
        errors = row.errors

        name = record["nume"]
        if not 3 <= len(name) <= 150:
            errors.append("Numele trebuie să aibă între 3 și 150 de caractere.")
        organizer = record["organizator"]
        if not 1 <= len(organizer) <= 150:
            errors.append("Organizatorul este obligatoriu (cel mult 150 de caractere).")
        message = record.get("mesaj_calendar", "")
        if len(message) > 200:
            errors.append("Mesajul din calendar are cel mult 200 de caractere.")

        activity_type = _TYPES.get(normalize(record["tip"]))
        if activity_type is None:
            errors.append("Tipul trebuie să fie „curs” sau „eveniment”.")
        facility = _find_facility(record["facilitate"], facilities)
        if facility is None:
            errors.append(f"Facilitatea „{record['facilitate']}” nu există.")

        day = _parse_date(record["data"])
        if day is None:
            errors.append("Data trebuie scrisă AAAA-LL-ZZ sau ZZ.LL.AAAA.")
        start, end = (
            _parse_time(record["ora_inceput"]),
            _parse_time(record["ora_sfarsit"]),
        )
        if start is None or end is None:
            errors.append("Orele trebuie scrise HH:MM (de ex. 10:00).")

        frequency = _RECURRENCE.get(normalize(record.get("repetare", "")))
        until = None
        if frequency is None:
            errors.append("Repetarea trebuie să fie goală, „o data” sau „saptamanal”.")
        elif frequency == RecurrenceFrequency.WEEKLY:
            until = _parse_date(record.get("pana_la", ""))
            if until is None:
                errors.append(
                    "Pentru repetare săptămânală completează „pana_la” "
                    "(AAAA-LL-ZZ sau ZZ.LL.AAAA)."
                )

        if errors:
            return row
        row.body = ActivityCreate(
            name=name,
            type=activity_type,
            facility_id=facility.id,
            organizer=organizer,
            start_time=datetime.combine(day, start),
            end_time=datetime.combine(day, end),
            recurrence=Recurrence(frequency=frequency, until=until),
            calendar_message=message or None,
        )
        return row

    # ---------- verificarea cu baza de date ----------
    def _check_all(self, rows: list[ParsedRow]) -> list[CheckedRow]:
        """Regulile activităților, suprapunerile cu baza de date și cele dintre
        rândurile fișierului."""
        checked: list[CheckedRow] = []
        # Aparițiile rândurilor corecte de până acum:
        # (facilitate, început, sfârșit, rândul din fișier).
        taken: list[tuple[int, datetime, datetime, int]] = []
        for parsed in rows:
            out = ImportRowOut(
                row=parsed.line, status="error", name=parsed.name, errors=parsed.errors
            )
            item = CheckedRow(parsed=parsed, out=out)
            checked.append(item)
            if parsed.body is None:
                continue
            try:
                facility, plan, conflicts = self.activities.check(parsed.body)
            except AppError as exc:
                out.errors = [exc.detail]
                continue
            intervals = [plan.interval(day) for day in plan.dates]
            out.facility_id, out.facility_name = facility.id, facility.name
            out.start_time, out.end_time = plan.start, plan.end
            out.occurrences = len(plan.dates)

            if conflicts.blocked:
                out.errors = [
                    "Se suprapune cu o activitate USV existentă sau cu o blocare "
                    "de mentenanță."
                ]
                continue
            clash = next(
                (
                    other_row
                    for other_facility, other_start, other_end, other_row in taken
                    for start, end in intervals
                    if other_facility == facility.id
                    and start < other_end
                    and other_start < end
                ),
                None,
            )
            if clash is not None:
                out.errors = [f"Se suprapune cu rândul {clash} din fișier."]
                continue

            taken.extend((facility.id, s, e, parsed.line) for s, e in intervals)
            item.booking_ids = {b.id for b in conflicts.bookings}
            out.affected_bookings = len(item.booking_ids)
            out.status = "conflict" if item.booking_ids else "ok"
        return checked

    def _summary(self, checked: list[CheckedRow]) -> ImportPreviewOut:
        """Totalurile previzualizării."""
        rows = [item.out for item in checked]
        booking_ids = set().union(*(item.booking_ids for item in checked))
        bookings = [
            b for b in (self.activities.bookings.get(i) for i in booking_ids) if b
        ]
        to_refund, refund_total = PaymentService(self.db).refundable(bookings)
        errors = sum(1 for r in rows if r.status == "error")
        return ImportPreviewOut(
            total_rows=len(rows),
            ok_rows=sum(1 for r in rows if r.status == "ok"),
            conflict_rows=sum(1 for r in rows if r.status == "conflict"),
            error_rows=errors,
            can_import=errors == 0,
            affected_bookings=len(booking_ids),
            payments_to_refund=to_refund,
            refund_total=money(refund_total),
            rows=rows,
        )


def _find_facility(value: str, facilities: list[Facility]) -> Facility | None:
    """Facilitatea după id sau după nume (fără diacritice și litere mari)."""
    if value.isdigit():
        return next((f for f in facilities if f.id == int(value)), None)
    wanted = normalize(value)
    return next((f for f in facilities if normalize(f.name) == wanted), None)


def _parse_date(value: str) -> date | None:
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(value: str) -> time | None:
    match = _TIME.fullmatch(value.strip())
    return time(int(match[1]), int(match[2])) if match else None
