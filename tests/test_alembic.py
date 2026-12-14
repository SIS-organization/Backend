"""Teste pentru migrările Alembic (KAN-15, KAN-88).

Baza de test este creată de conftest cu `alembic upgrade head`. Aici migrările
mai rulează o dată, într-o schemă separată (`alembic_check`), iar `schema.sql`
în alta (`schema_sql_check`), totul într-o tranzacție anulată la final: nu
rămâne nimic în urmă și nu e nevoie de drepturi pentru baze de date noi.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.core.database import engine

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "alembic_check"
SCHEMA_SQL = "schema_sql_check"
# Tabelele care nu fac parte din schemă: cea a Alembic și copia facilităților
# făcută de conftest pentru teste.
IGNORED_TABLES = ("alembic_version", "test_seed_facilities")

# Structura unei scheme, citită din catalogul PostgreSQL. Fiecare interogare
# primește numele schemei ca parametru `s` și tabelele ignorate ca `ignored`.
CATALOG_QUERIES = {
    "coloane": """
        SELECT table_name, column_name, data_type, udt_name, is_nullable,
               column_default, character_maximum_length, numeric_precision,
               numeric_scale
        FROM information_schema.columns
        WHERE table_schema = :s AND table_name NOT IN :ignored
        ORDER BY 1, 2
    """,
    "enumuri": """
        SELECT t.typname, array_agg(e.enumlabel ORDER BY e.enumsortorder)::text
        FROM pg_type t
        JOIN pg_enum e ON e.enumtypid = t.oid
        JOIN pg_namespace n ON n.oid = t.typnamespace
        WHERE n.nspname = :s
        GROUP BY t.typname ORDER BY 1
    """,
    "constrângeri": """
        SELECT cl.relname, c.conname, c.contype, pg_get_constraintdef(c.oid)
        FROM pg_constraint c
        JOIN pg_class cl ON cl.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = cl.relnamespace
        WHERE n.nspname = :s AND cl.relname NOT IN :ignored
        ORDER BY 1, 2
    """,
    "indexuri": """
        SELECT tablename, indexname, indexdef
        FROM pg_indexes
        WHERE schemaname = :s AND tablename NOT IN :ignored
        ORDER BY 1, 2
    """,
    "triggere": """
        SELECT cl.relname, t.tgname, pg_get_triggerdef(t.oid)
        FROM pg_trigger t
        JOIN pg_class cl ON cl.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = cl.relnamespace
        WHERE n.nspname = :s AND NOT t.tgisinternal
        ORDER BY 1, 2
    """,
    "funcții": """
        SELECT p.proname, pg_get_function_identity_arguments(p.oid), p.prosrc
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname = :s
        ORDER BY 1, 2
    """,
}


def _alembic_config(connection: Connection) -> Config:
    """Configurarea din alembic.ini, care rulează pe conexiunea dată."""
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["connection"] = connection
    # Fără configurarea logurilor din alembic.ini (ar strica logurile pytest).
    config.attributes["configure_logger"] = False
    return config


def _structure(connection: Connection, schema: str) -> dict[str, list[tuple]]:
    """Structura unei scheme, fără numele schemelor (ca să poată fi comparate)."""

    def clean(value: object) -> object:
        if isinstance(value, str):
            for name in (SCHEMA, SCHEMA_SQL, "public"):
                value = value.replace(f"{name}.", "")
        return value

    def rows(sql: str) -> list[tuple]:
        statement, params = text(sql), {"s": schema}
        if ":ignored" in sql:
            statement = statement.bindparams(bindparam("ignored", expanding=True))
            params["ignored"] = list(IGNORED_TABLES)
        return [
            tuple(clean(v) for v in row)
            for row in connection.execute(statement, params)
        ]

    return {name: rows(sql) for name, sql in CATALOG_QUERIES.items()}


def _run_sql_file(connection: Connection, path: Path) -> None:
    """Rulează un fișier SQL cu mai multe instrucțiuni, în tranzacția curentă."""
    connection.connection.driver_connection.execute(path.read_text(encoding="utf-8"))


def _use_new_schema(connection: Connection, schema: str) -> None:
    """Creează o schemă goală și o pune SINGURA în search_path, ca scripturile
    să nu vadă (și să nu atingă) tabelele din `public`."""
    connection.execute(text(f"CREATE SCHEMA {schema}"))
    connection.execute(text(f"SET LOCAL search_path TO {schema}"))


@pytest.fixture
def check_connection() -> Iterator[Connection]:
    """O conexiune pe schema goală `alembic_check`.

    Totul se face într-o tranzacție anulată la final (DDL-ul PostgreSQL este
    tranzacțional), deci schemele create dispar după test.
    """
    with engine.connect() as connection:
        transaction = connection.begin()
        try:
            _use_new_schema(connection, SCHEMA)
            yield connection
        finally:
            transaction.rollback()


def test_test_database_is_built_by_alembic():
    """Baza de test (pe care rulează toate testele) a fost creată de Alembic și
    este la ultima revizie."""
    config = Config(str(ROOT / "alembic.ini"))
    head = ScriptDirectory.from_config(config).get_current_head()
    with engine.connect() as connection:
        version = connection.execute(
            text("SELECT version_num FROM public.alembic_version")
        ).scalar_one()
    assert version == head


def test_upgrade_creates_the_same_schema_as_schema_sql(check_connection):
    """`alembic upgrade head` pe o schemă goală = structura creată de schema.sql:
    aceleași coloane, enumuri, constrângeri, indexuri, triggere și funcții."""
    command.upgrade(_alembic_config(check_connection), "head")
    _use_new_schema(check_connection, SCHEMA_SQL)
    _run_sql_file(check_connection, ROOT / "database" / "schema.sql")

    created = _structure(check_connection, SCHEMA)
    expected = _structure(check_connection, SCHEMA_SQL)
    for part, rows in expected.items():
        assert rows, f"schema.sql nu are {part}?"
        assert created[part] == rows, f"Diferență la {part}"


def test_upgrade_records_the_head_revision(check_connection):
    """După migrare, baza este marcată la ultima revizie."""
    config = _alembic_config(check_connection)
    command.upgrade(config, "head")

    head = ScriptDirectory.from_config(config).get_current_head()
    version = check_connection.execute(
        text(f"SELECT version_num FROM {SCHEMA}.alembic_version")
    ).scalar_one()
    assert version == head == "0006"


def test_second_upgrade_does_nothing(check_connection):
    """O a doua rulare nu mai aplică nimic și nu dă erori."""
    config = _alembic_config(check_connection)
    command.upgrade(config, "head")
    before = _structure(check_connection, SCHEMA)

    command.upgrade(config, "head")
    assert _structure(check_connection, SCHEMA) == before


def test_seed_runs_on_the_migrated_schema(check_connection):
    """Datele de pornire (seed.sql) se încarcă pe schema creată de Alembic."""
    command.upgrade(_alembic_config(check_connection), "head")
    _run_sql_file(check_connection, ROOT / "database" / "seed.sql")

    facilities = check_connection.execute(
        text(f"SELECT count(*) FROM {SCHEMA}.facilities")
    ).scalar_one()
    assert facilities == 4


def test_refuses_a_database_that_already_has_tables(check_connection):
    """Pe o bază creată fără Alembic (cu schema.sql și date), migrarea se
    oprește cu mesajul despre `alembic stamp` și datele rămân neatinse."""
    _run_sql_file(check_connection, ROOT / "database" / "schema.sql")
    _run_sql_file(check_connection, ROOT / "database" / "seed.sql")

    # Ca în linia de comandă: o rulare eșuată se anulează în întregime.
    attempt = check_connection.begin_nested()
    with pytest.raises(RuntimeError, match="alembic stamp 0001"):
        command.upgrade(_alembic_config(check_connection), "head")
    attempt.rollback()

    assert (
        check_connection.execute(
            text(f"SELECT to_regclass('{SCHEMA}.alembic_version')")
        ).scalar_one()
        is None
    )
    assert (
        check_connection.execute(
            text(f"SELECT count(*) FROM {SCHEMA}.facilities")
        ).scalar_one()
        == 4
    )


def test_downgrade_of_the_initial_schema_is_refused(check_connection):
    """Revenirea sub schema inițială ar șterge toate datele: nu se permite."""
    config = _alembic_config(check_connection)
    command.upgrade(config, "head")

    with pytest.raises(RuntimeError, match="nu este permisă"):
        command.downgrade(config, "base")


def test_initial_snapshot_never_drops_anything():
    """Copia fixă a schemei nu are instrucțiuni DROP (nu șterge date)."""
    sql = ROOT / "database" / "alembic" / "sql" / "0001_schema_initiala.sql"
    lines = [
        line
        for line in sql.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("--")
    ]
    assert not any("DROP " in line.upper() for line in lines)


def test_alembic_ini_has_only_ascii_characters():
    """Pe Windows, Alembic citește alembic.ini cu codarea sistemului (cp1252):
    o diacritică (ș, ț, „”) dă UnicodeDecodeError la orice comandă."""
    content = (ROOT / "alembic.ini").read_bytes()
    assert content.isascii()
