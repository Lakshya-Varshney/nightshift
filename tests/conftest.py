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
    from nightshift.pipeline.seed import ensure_seeded, seed

    traces_dir: Path = tmp_path_factory.mktemp("seed-traces")
    with psycopg.connect(Settings.for_host("admin").db.conninfo(), connect_timeout=5, autocommit=True) as connection:
        # A run of the real agent against this database (a demo, a manual test) leaves published batches, snapshots
        # and baselines learned from them. The suite assumes the seeded state, so start from it exactly.
        polluted = connection.execute(
            "SELECT (SELECT count(*) FROM prod.batch_ledger WHERE source <> 'seed')"
            " + (SELECT count(*) FROM prod.snapshots)"
        ).fetchone()
        if polluted and polluted[0]:
            seed(connection, traces_dir)
        else:
            ensure_seeded(connection, traces_dir)


NOT_SEED = "(SELECT batch_id FROM raw.file_receipts WHERE source <> 'seed')"
_CLEAN_UP_BATCHES = (
    "DELETE FROM staging.soak_state",
    "DELETE FROM staging.notice_claims",
    "DELETE FROM staging.notices",
    "DELETE FROM prod.snapshot_daily_revenue",
    "DELETE FROM prod.snapshot_customer_ltv",
    "DELETE FROM prod.snapshots",
    "DELETE FROM control.verifications",
    "DELETE FROM quarantine.order_rows",
    "DELETE FROM staging.idempotency_keys",
    "DELETE FROM staging.incidents",
    "DELETE FROM staging.stale_flags",
    "DELETE FROM staging.undo_log",
    "DELETE FROM staging.order_rows_backup",
    f"DELETE FROM staging.derived_files WHERE batch_id IN {NOT_SEED}",
    f"DELETE FROM staging.findings WHERE batch_id IN {NOT_SEED}"
    " OR batch_id NOT IN (SELECT batch_id FROM raw.file_receipts)",
    f"DELETE FROM staging.batch_state WHERE batch_id IN {NOT_SEED}",
    f"DELETE FROM staging.order_rows WHERE batch_id IN {NOT_SEED}",
    f"DELETE FROM raw.order_rows WHERE batch_id IN {NOT_SEED}",
    f"DELETE FROM prod.orders WHERE batch_id IN {NOT_SEED}",
    "DELETE FROM prod.batch_ledger WHERE source <> 'seed'",
    "DELETE FROM raw.file_receipts WHERE source <> 'seed'",
)

PROD_TABLES_FOR_FINGERPRINT = (
    ("prod.customers", "customer_id"),
    ("prod.orders", "order_id"),
    ("prod.daily_revenue", "revenue_date"),
    ("prod.customer_ltv", "customer_id"),
    ("prod.batch_ledger", "batch_id"),
)


def prod_fingerprint(connection: psycopg.Connection) -> dict[str, tuple[int, str]]:
    """(row count, md5 of every row as text, updated_at included) for the five prod data tables."""
    result: dict[str, tuple[int, str]] = {}
    for table, key in PROD_TABLES_FOR_FINGERPRINT:
        row = connection.execute(
            f"SELECT count(*), md5(coalesce(string_agg(t::text, '|' ORDER BY t.{key}), '')) FROM {table} t"  # type: ignore[arg-type]
        ).fetchone()
        assert row is not None
        result[table] = (int(row[0]), str(row[1]))
    return result


@pytest.fixture(scope="session")
def prod_baseline(seeded: None) -> dict[str, list[tuple]]:
    """The two derived tables exactly as seeded, so a test that publishes can be undone to the byte."""
    with psycopg.connect(Settings.for_host("admin").db.conninfo(), connect_timeout=5, autocommit=True) as admin:
        return {
            "daily_revenue": admin.execute("SELECT * FROM prod.daily_revenue").fetchall(),
            "customer_ltv": admin.execute("SELECT * FROM prod.customer_ltv").fetchall(),
        }


@pytest.fixture(scope="session")
def wipe_connection(seeded: None) -> Iterator[psycopg.Connection]:
    """One admin connection for all cleanup: opening a fresh one per test costs more than the cleanup."""
    with psycopg.connect(Settings.for_host("admin").db.conninfo(), connect_timeout=5, autocommit=True) as admin:
        yield admin


@pytest.fixture
def clean_batches(wipe_connection: psycopg.Connection, prod_baseline: dict[str, list[tuple]]) -> Iterator[None]:
    """After the test, remove every batch it landed (anything not seeded) and put prod back exactly as seeded.

    The test database is the dev database and control.trace cannot be truncated, so tests clean
    up their own rows instead of resetting the database. The session fixture `seeded` starts every run
    from the seeded state, so no wipe is needed before the first test."""
    yield
    admin = wipe_connection
    published = admin.execute("SELECT count(*) FROM prod.batch_ledger WHERE source <> 'seed'").fetchone()
    touched = admin.execute("SELECT count(*) FROM prod.snapshots").fetchone()
    admin.execute("; ".join(_CLEAN_UP_BATCHES))  # type: ignore[arg-type]
    if (published and published[0]) or (touched and touched[0]):
        admin.execute("DELETE FROM prod.daily_revenue")
        admin.execute("DELETE FROM prod.customer_ltv")
        with admin.cursor() as cursor:
            cursor.executemany("INSERT INTO prod.daily_revenue VALUES (%s, %s, %s, %s)", prod_baseline["daily_revenue"])
            cursor.executemany("INSERT INTO prod.customer_ltv VALUES (%s, %s, %s, %s)", prod_baseline["customer_ltv"])
