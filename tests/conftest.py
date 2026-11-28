"""Shared fixtures. Database tests connect as each real role to the compose database."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import psycopg
import pytest

from nightshift.config import Role, Settings

Connect = Callable[..., psycopg.Connection]


@pytest.fixture(scope="session")
def database() -> None:
    """Skip database tests, with the fix in the message, when Postgres is not up."""
    try:
        psycopg.connect(Settings.for_host("admin").db.conninfo(), connect_timeout=3).close()
    except psycopg.OperationalError as error:
        pytest.skip(f"database not reachable ({str(error).strip()}); run: docker compose up -d --wait db")


@pytest.fixture
def connect() -> Callable[..., psycopg.Connection]:
    """connect(role, autocommit=True) opens a connection as ns_admin, ns_agent or ns_control."""
    opened: list[psycopg.Connection] = []

    def _connect(role: Role, *, autocommit: bool = True) -> psycopg.Connection:
        settings = Settings.for_host(role)
        connection = psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=autocommit)
        opened.append(connection)
        return connection

    yield _connect
    for connection in opened:
        if not connection.closed:
            connection.close()


@pytest.fixture(scope="session")
def seeded(database: None, tmp_path_factory: pytest.TempPathFactory) -> None:
    """The ShopSmart history, seeded once per test session (and skipped if it is already there)."""
    from nightshift.pipeline.seed import ensure_seeded

    traces_dir: Path = tmp_path_factory.mktemp("seed-traces")
    with psycopg.connect(
        Settings.for_host("admin").db.conninfo(), connect_timeout=5, autocommit=True
    ) as connection:
        ensure_seeded(connection, traces_dir)


_CLEAN_UP_BATCHES = (
    "DELETE FROM staging.findings WHERE batch_id IN (SELECT batch_id FROM raw.file_receipts WHERE source <> 'seed')",
    "DELETE FROM staging.batch_state WHERE batch_id IN (SELECT batch_id FROM raw.file_receipts WHERE source <> 'seed')",
    "DELETE FROM staging.order_rows WHERE batch_id IN (SELECT batch_id FROM raw.file_receipts WHERE source <> 'seed')",
    "DELETE FROM raw.order_rows WHERE batch_id IN (SELECT batch_id FROM raw.file_receipts WHERE source <> 'seed')",
    "DELETE FROM raw.file_receipts WHERE source <> 'seed'",
)


@pytest.fixture
def clean_batches(seeded: None) -> Iterator[None]:
    """Remove every batch a test landed (anything not seeded), before and after the test.

    The test database is the dev database and control.trace cannot be truncated, so tests clean
    up their own rows instead of resetting the database."""
    def wipe() -> None:
        with psycopg.connect(Settings.for_host("admin").db.conninfo(), connect_timeout=5, autocommit=True) as admin:
            for statement in _CLEAN_UP_BATCHES:
                admin.execute(statement)  # type: ignore[arg-type]

    wipe()
    yield
    wipe()
