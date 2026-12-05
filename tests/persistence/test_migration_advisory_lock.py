"""The advisory lock in migrations/env.py, exercised with real `alembic upgrade head` processes
(like several replicas starting at once) against a throwaway database."""

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, inspect, text

from invoice_intake_service.persistence.database_session import MIGRATION_ADVISORY_LOCK_KEY

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
LOCK_TEST_DATABASE = "invoice_intake_migration_lock_test"
HEAD_REVISION = "0002"


@pytest.fixture
def fresh_database_url(database_engine: Engine) -> Iterator[str]:
    maintenance_engine = create_engine(
        database_engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    with maintenance_engine.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{LOCK_TEST_DATABASE}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{LOCK_TEST_DATABASE}"'))
    yield database_engine.url.set(database=LOCK_TEST_DATABASE).render_as_string(hide_password=False)
    with maintenance_engine.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{LOCK_TEST_DATABASE}" WITH (FORCE)'))
    maintenance_engine.dispose()


def start_migration(database_url: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=REPOSITORY_ROOT,
        env={**os.environ, "DATABASE_URL": database_url},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


def current_revision(database_url: str) -> str | None:
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            if not inspect(connection).has_table("alembic_version"):
                return None
            return connection.scalar(text("SELECT version_num FROM alembic_version"))
    finally:
        engine.dispose()


def test_migration_waits_while_another_process_holds_the_lock(fresh_database_url: str) -> None:
    lock_holder = create_engine(fresh_database_url)
    with lock_holder.connect() as connection:
        connection.execute(
            text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_ADVISORY_LOCK_KEY}
        )
        connection.commit()

        migration = start_migration(fresh_database_url)
        time.sleep(3)

        assert migration.poll() is None, "migration did not wait for the lock"
        assert current_revision(fresh_database_url) is None

        connection.execute(
            text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_ADVISORY_LOCK_KEY}
        )
        connection.commit()
    lock_holder.dispose()

    output, _ = migration.communicate(timeout=60)
    assert migration.returncode == 0, output.decode()
    assert current_revision(fresh_database_url) == HEAD_REVISION


def test_concurrent_migrations_both_succeed(fresh_database_url: str) -> None:
    migrations = [start_migration(fresh_database_url) for _ in range(3)]

    outputs = [migration.communicate(timeout=60)[0].decode() for migration in migrations]

    assert [migration.returncode for migration in migrations] == [0, 0, 0], outputs
    assert current_revision(fresh_database_url) == HEAD_REVISION
    # Exactly one process applied the migrations; the others found the schema at head.
    assert sum("Running upgrade  -> 0001" in output for output in outputs) == 1


def test_lock_is_released_after_migrating(fresh_database_url: str) -> None:
    migration = start_migration(fresh_database_url)
    migration.communicate(timeout=60)

    engine = create_engine(fresh_database_url)
    with engine.connect() as connection:
        acquired = connection.scalar(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": MIGRATION_ADVISORY_LOCK_KEY}
        )
        connection.execute(
            text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_ADVISORY_LOCK_KEY}
        )
    engine.dispose()
    assert acquired is True
