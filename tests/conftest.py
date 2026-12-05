"""Shared database fixtures.

Database tests run against `TEST_DATABASE_URL` (a separate `invoice_intake_test` database).
The schema is built by the real Alembic migrations, and every test runs inside a transaction
that is rolled back, so tests never see each other's rows.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, make_url, text
from sqlalchemy.orm import Session, sessionmaker

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def _test_database_url() -> str:
    test_database_url = os.environ.get("TEST_DATABASE_URL", "")
    if test_database_url:
        return test_database_url
    if os.environ.get("REQUIRE_DATABASE_TESTS") == "1":
        pytest.fail("TEST_DATABASE_URL is not set; database tests cannot run.")
    pytest.skip("TEST_DATABASE_URL is not set; run with `docker compose run --rm test`.")


def _create_database_if_missing(test_database_url: str) -> None:
    url = make_url(test_database_url)
    database_name = url.database
    if not database_name or not database_name.endswith("_test"):
        # Guard: never point the test suite at a real database.
        pytest.fail("TEST_DATABASE_URL must name a database ending in '_test'.")
    maintenance_engine = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance_engine.connect() as connection:
        exists = connection.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": database_name}
        ).scalar()
        if not exists:
            connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    maintenance_engine.dispose()


def _migrate_to_head(test_database_url: str) -> None:
    alembic_config = Config(str(REPOSITORY_ROOT / "alembic.ini"))
    alembic_config.attributes["database_url"] = test_database_url
    command.upgrade(alembic_config, "head")


@pytest.fixture(scope="session")
def database_engine() -> Iterator[Engine]:
    test_database_url = _test_database_url()
    _create_database_if_missing(test_database_url)
    _migrate_to_head(test_database_url)
    engine = create_engine(test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def database_connection(database_engine: Engine) -> Iterator[Connection]:
    """A connection inside a transaction that is always rolled back after the test."""
    connection = database_engine.connect()
    outer_transaction = connection.begin()
    try:
        yield connection
    finally:
        outer_transaction.rollback()
        connection.close()


@pytest.fixture
def session_factory(database_connection: Connection) -> sessionmaker[Session]:
    """Sessions bound to the test connection. Their commits become savepoints of the outer
    transaction, so code that commits (the service) still leaves nothing behind."""
    return sessionmaker(
        bind=database_connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
def database_session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session
