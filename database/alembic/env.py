"""Mediul în care rulează migrările Alembic (KAN-15).

Adresa bazei de date vine din setările aplicației (DATABASE_URL din .env), nu
din alembic.ini, ca parola să rămână doar în .env. Testele pot da o conexiune
gata deschisă prin `config.attributes["connection"]` (de exemplu cu altă schemă
în search_path), caz în care migrările rulează pe ea.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool

import app.models  # noqa: F401  (înregistrează toate tabelele în Base.metadata)
from app.core.config import get_settings
from app.core.database import Base

config = context.config

# Logurile din alembic.ini (doar când e rulat din linia de comandă).
if config.config_file_name is not None and config.attributes.get(
    "configure_logger", True
):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Modelele SQLAlchemy, pentru `alembic revision --autogenerate`. Generarea automată
# nu vede triggerele și funcțiile din SQL, deci o migrare generată se verifică
# întotdeauna de mână înainte de commit.
target_metadata = Base.metadata


def _configure(connection: Connection) -> None:
    """Pregătește contextul Alembic pe o conexiune deschisă."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # Toate migrările dintr-o rulare într-o singură tranzacție: dacă una
        # eșuează, baza rămâne exact cum era.
        transaction_per_migration=False,
        compare_type=True,
    )


def run_migrations_offline() -> None:
    """Modul `--sql`: scrie SQL-ul migrărilor pe ecran, fără să se conecteze."""
    context.configure(
        url=get_settings().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Modul normal: se conectează la bază și aplică migrările."""
    connection = config.attributes.get("connection")
    if connection is not None:
        # Conexiunea dată de teste; tranzacția ei o gestionează cine a dat-o.
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()
        return

    # NullPool: o singură conexiune, închisă la final (comanda se termină).
    engine = create_engine(get_settings().database_url, poolclass=NullPool)
    with engine.connect() as connection:
        _configure(connection)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
