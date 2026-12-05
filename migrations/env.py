import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, text

from invoice_intake_service.persistence.database_session import MIGRATION_ADVISORY_LOCK_KEY
from invoice_intake_service.persistence.database_tables import Base

config = context.config

if config.config_file_name is not None:
    # Keep loggers created before migrations (e.g. the app's, when migrating in-process).
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    # Tests pass the URL through `attributes` so it never goes through ini interpolation.
    database_url = config.attributes.get("database_url") or os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")
    return database_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url())
    with engine.connect() as connection:
        # Session-level lock: waits while another process migrates, survives the commits below,
        # and is released explicitly (or when the connection closes, if this process dies).
        lock_parameters = {"key": MIGRATION_ADVISORY_LOCK_KEY}
        connection.execute(text("SELECT pg_advisory_lock(:key)"), lock_parameters)
        connection.commit()
        try:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.rollback()  # a failed migration leaves an aborted transaction
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), lock_parameters)
            connection.commit()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
