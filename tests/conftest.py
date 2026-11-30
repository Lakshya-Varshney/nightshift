"""Shared fixtures. Database tests connect as each real role to the compose database."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import psycopg
import pytest

from nightshift.config import Role, Settings

Connect = Callable[..., psycopg.Connection]

if sys.platform == "win32":  # psycopg 3 cannot use the default Windows event loop (CLAUDE.md golden rule 9)
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# The soak re-checks a verified batch for a few real seconds before it publishes. Tests that are not about the soak
# must not wait for it; the soak tests pass their own seconds and an injected sleep.
os.environ.setdefault("NS_SOAK_SECONDS", "0")


def restore_agent(admin: psycopg.Connection) -> None:
    """Undo a kill: the agent may log in, the kill flag is off, and the newest signal is not a kill. A kill test that
    fails half way must not leave the role locked out for every test after it."""
    admin.execute("ALTER ROLE ns_agent LOGIN")
    admin.execute("UPDATE control.flags SET value = 'off' WHERE name = 'kill_switch' AND value <> 'off'")
    latest = admin.execute("SELECT kind FROM control.kill_signals ORDER BY id DESC LIMIT 1").fetchone()
    if latest and latest[0] == "kill":
        admin.execute(
            "INSERT INTO control.kill_signals (kind, issued_by, reason) VALUES ('unkill', 'tests', 'restore')"
        )


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Every test marked `db` needs the database, so it requests the `database` fixture, which skips it (or fails it, with
    NS_REQUIRE_DB) when Postgres is not reachable. Without this, a `db` test that does not happen to use a database fixture
    would fail with a connection error on a machine that has no stack, such as the hosted Windows and macOS CI runners."""
    for item in items:
        if item.get_closest_marker("db") and "database" not in item.fixturenames:
            item.fixturenames.append("database")


@pytest.fixture(scope="session")
def database() -> None:
    """Skip database tests, with the fix in the message, when Postgres is not up."""
    try:
        with psycopg.connect(Settings.for_host("admin").db.conninfo(), connect_timeout=3, autocommit=True) as admin:
            restore_agent(admin)  # a run that was interrupted during a kill test must not poison this one
    except psycopg.OperationalError as error:
        message = f"database not reachable ({str(error).strip()}); run: docker compose up -d --wait db"
        if os.environ.get(
            "NS_REQUIRE_DB"
        ):  # CI sets this on the job that has the stack: a missing database must fail, not skip
            pytest.fail(message)
        pytest.skip(message)


@pytest.fixture(scope="session")
def _idle_connections() -> Iterator[dict[str, list[psycopg.Connection]]]:
    """Connections handed back by finished tests, per role. Opening one costs about 17 ms and the suite used 800+,
    so most tests reuse a clean one. Tests that look at or change sessions are marked `fresh_connections`."""
    idle: dict[str, list[psycopg.Connection]] = {}
    yield idle
    for connections in idle.values():
        for connection in connections:
            if not connection.closed:
                connection.close()


def _reusable(connection: psycopg.Connection) -> bool:
    """Back to a clean, idle session, or not reusable (closed, broken, or killed by the test)."""
    try:
        if connection.closed:
            return False
        if connection.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            connection.rollback()
        connection.autocommit = True
        connection.execute("SELECT 1")
        return True
    except psycopg.Error:
        return False


@pytest.fixture
def connect(
    request: pytest.FixtureRequest, _idle_connections: dict[str, list[psycopg.Connection]], database: None
) -> Iterator[Callable[..., psycopg.Connection]]:
    """connect(role, autocommit=True) gives a connection as ns_admin, ns_agent or ns_control."""
    fresh = request.node.get_closest_marker("fresh_connections") is not None
    opened: list[tuple[str, psycopg.Connection]] = []

    def _connect(role: Role, *, autocommit: bool = True) -> psycopg.Connection:
        pool = _idle_connections.setdefault(role, [])
        connection = None
        while pool and not fresh and connection is None:
            candidate = pool.pop()
            connection = candidate if _reusable(candidate) else None  # a test may have killed it while it sat idle
        if connection is None:
            settings = Settings.for_host(role)
            connection = psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=autocommit)
        else:
            connection.autocommit = autocommit
        opened.append((role, connection))
        return connection

    yield _connect
    for role, connection in opened:
        if fresh or not _reusable(connection):
            if not connection.closed:
                connection.close()
        else:
            _idle_connections.setdefault(role, []).append(connection)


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
    "DELETE FROM control.approval_snapshots",
    "DELETE FROM control.approvals",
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
