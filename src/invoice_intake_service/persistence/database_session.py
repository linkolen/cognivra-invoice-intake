from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

# Postgres advisory lock taken by `migrations/env.py`, so concurrent `migrate` runs
# (several replicas starting at once) apply migrations one at a time.
MIGRATION_ADVISORY_LOCK_KEY = 4_120_250_001


def create_database_engine(database_url: str) -> Engine:
    # pool_pre_ping drops dead connections after a database restart instead of failing a request.
    return create_engine(database_url, pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def check_database_connection(engine: Engine) -> bool:
    """True when a trivial query succeeds. Used by `/health`."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return False
    return True
