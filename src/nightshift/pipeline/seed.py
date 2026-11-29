"""`python -m nightshift seed`: build the ShopSmart pipeline and 14 days of clean history.

Runs as ns_admin, because nobody else may write prod. It does not weaken prod.publish_batch:
seed is the one-off bootstrap that stands in for fourteen days of earlier, already published
batches. Every later batch goes through ingest and the gate.

Data flows the same way real batches do, raw then staging then prod.orders, using set-based
SQL and COPY so 336 batches load in about a second. Faker runs with a fixed seed and every
order comes from a per-hour seeded generator, so two runs produce byte-identical files.

Seed resets the tables it owns first, so it is safe to run again. It never touches
control.trace, which cannot be changed by any role.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import psycopg

from nightshift.audit.baselines import learn_baselines
from nightshift.control.trace import TraceWriter
from nightshift.pipeline.generate import (
    arrival_time,
    history_bytes,
    make_customers,
    make_rows,
)
from nightshift.pipeline.schema import (
    CONTRACTED_ALIASES,
    FEED,
    FEED_COLUMNS,
    FEED_SCHEMA,
    HISTORY_HOURS,
    LINEAGE,
    TABLE_INFO,
    batch_file_name,
    batch_stem,
    history_hours,
)

RESET_TABLES = (
    "control.approval_snapshots",  # approvals point at batches that a reset removes: a stale one could never run
    "control.approvals",
    "staging.soak_state",
    "staging.notice_claims",
    "staging.notices",
    "prod.snapshot_daily_revenue",
    "prod.snapshot_customer_ltv",
    "prod.snapshots",
    "control.verifications",
    "quarantine.order_rows",
    "staging.derived_files",
    "staging.order_rows_backup",
    "staging.undo_log",
    "staging.idempotency_keys",
    "staging.incidents",
    "staging.stale_flags",
    "staging.finding_rows",
    "staging.findings",
    "staging.batch_state",
    "staging.order_rows",
    "raw.order_rows",
    "raw.file_receipts",
    "prod.daily_revenue",
    "prod.customer_ltv",
    "prod.orders",
    "prod.customers",
    "prod.batch_ledger",
    "meta.baselines",
    "meta.column_aliases",
    "meta.lineage",
    "meta.catalog",
    "meta.table_info",
)

ROW_COLUMNS = (
    "batch_id, row_num, order_id, customer_id, order_ts, amount, shipping_amount, "
    "discount_amount, status, channel, extra"
)

OTHER_CATALOG = (
    # (table, column, ordinal, type, nullable, key)
    ("customers", "customer_id", 1, "text", False, True),
    ("customers", "name", 2, "text", False, False),
    ("customers", "email", 3, "text", True, False),
    ("customers", "created_at", 4, "timestamp", False, False),
    ("daily_revenue", "revenue_date", 1, "date", False, True),
    ("daily_revenue", "order_count", 2, "integer", False, False),
    ("daily_revenue", "revenue", 3, "numeric", False, False),
    ("daily_revenue", "updated_at", 4, "timestamp", False, False),
    ("customer_ltv", "customer_id", 1, "text", False, True),
    ("customer_ltv", "order_count", 2, "integer", False, False),
    ("customer_ltv", "lifetime_value", 3, "numeric", False, False),
    ("customer_ltv", "updated_at", 4, "timestamp", False, False),
)


@dataclass(frozen=True)
class SeedResult:
    run_id: str
    batches: int
    orders: int
    customers: int


def history_fingerprint() -> dict[str, str]:
    """batch_id -> sha256 of every history file, computed without a database."""
    return {batch_stem(hour): hashlib.sha256(history_bytes(hour)).hexdigest() for hour in history_hours()}


def is_seeded(connection: psycopg.Connection) -> bool:
    """True when the database already holds exactly the history this code would generate."""
    stored = dict(connection.execute("SELECT batch_id, sha256 FROM raw.file_receipts WHERE source = 'seed'").fetchall())
    if stored != history_fingerprint():
        return False
    ledger = connection.execute("SELECT count(*) FROM prod.batch_ledger WHERE source = 'seed'").fetchone()
    customers = connection.execute("SELECT count(*) FROM prod.customers").fetchone()
    assert ledger is not None and customers is not None
    baselines = connection.execute("SELECT count(*) FROM meta.baselines").fetchone()
    assert baselines is not None
    return ledger[0] == HISTORY_HOURS and customers[0] > 0 and baselines[0] > 0


def _load_metadata(connection: psycopg.Connection) -> None:
    for table, kind, criticality, owner, description in TABLE_INFO:
        connection.execute(
            "INSERT INTO meta.table_info VALUES (%s, %s, %s, %s, %s, %s)",
            (FEED_SCHEMA, table, kind, criticality, owner, description),
        )
    for ordinal, column in enumerate(FEED_COLUMNS, start=1):
        connection.execute(
            "INSERT INTO meta.catalog VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                FEED_SCHEMA,
                FEED,
                column.name,
                ordinal,
                column.data_type,
                column.nullable,
                column.key,
                column.optional,
                list(column.allowed_values) if column.allowed_values else None,
            ),
        )
    for table, column, ordinal, data_type, nullable, key in OTHER_CATALOG:
        connection.execute(
            "INSERT INTO meta.catalog (schema_name, table_name, column_name, ordinal, data_type, is_nullable, is_key)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (FEED_SCHEMA, table, column, ordinal, data_type, nullable, key),
        )
    for upstream, downstream in LINEAGE:
        connection.execute(
            "INSERT INTO meta.lineage VALUES (%s, %s, %s, %s)",
            (FEED_SCHEMA, upstream, FEED_SCHEMA, downstream),
        )
    for alias, canonical in CONTRACTED_ALIASES.items():
        connection.execute(
            "INSERT INTO meta.column_aliases VALUES (%s, %s, %s, %s, %s)",
            (FEED, alias, canonical, "2026-10-01", "Renamed by the platform team; agreed in advance."),
        )


def _load_customers(connection: psycopg.Connection) -> int:
    customers = make_customers()
    with (
        connection.cursor() as cursor,
        cursor.copy("COPY prod.customers (customer_id, name, email, created_at) FROM STDIN") as copy,
    ):
        for customer in customers:
            copy.write_row((customer["customer_id"], customer["name"], customer["email"], customer["created_at"]))
    return len(customers)


def _load_history(connection: psycopg.Connection) -> int:
    """Receipts for all 336 files, then their rows through raw, staging and prod.orders."""
    total_rows = 0
    with connection.cursor() as cursor:
        for hour in history_hours():
            content = history_bytes(hour)
            cursor.execute(
                "INSERT INTO raw.file_receipts (batch_id, file_name, sha256, size_bytes, received_at, source, content)"
                " VALUES (%s, %s, %s, %s, %s, 'seed', %s)",
                (
                    batch_stem(hour),
                    batch_file_name(hour),
                    hashlib.sha256(content).hexdigest(),
                    len(content),
                    arrival_time(hour),
                    content,
                ),
            )
        with cursor.copy(f"COPY raw.order_rows ({ROW_COLUMNS}) FROM STDIN") as copy:
            for hour in history_hours():
                batch_id = batch_stem(hour)
                for row_num, row in enumerate(make_rows(hour), start=1):
                    copy.write_row(
                        (
                            batch_id,
                            row_num,
                            row["order_id"],
                            row["customer_id"],
                            row["order_ts"],
                            row["amount"],
                            row["shipping_amount"],
                            row["discount_amount"],
                            row["status"],
                            None,
                            "{}",
                        )
                    )
                    total_rows += 1
        cursor.execute(f"INSERT INTO staging.order_rows ({ROW_COLUMNS}) SELECT {ROW_COLUMNS} FROM raw.order_rows")  # noqa: S608
        cursor.execute(
            """
            INSERT INTO prod.orders (order_id, customer_id, order_ts, amount, shipping_amount,
                                     discount_amount, status, batch_id, channel)
            SELECT order_id, customer_id, order_ts::timestamptz, amount::numeric, shipping_amount::numeric,
                   discount_amount::numeric, status, batch_id, channel
            FROM staging.order_rows ORDER BY batch_id, row_num
            """
        )
        cursor.execute(
            """
            INSERT INTO staging.batch_state (batch_id, status, issues, data_rows, header_roles)
            SELECT batch_id, 'published', '{}', count(*), '{}' FROM staging.order_rows GROUP BY batch_id
            """
        )
        cursor.execute(
            """
            INSERT INTO prod.batch_ledger (batch_id, sha256, row_count, published_at, source)
            SELECT r.batch_id, r.sha256, count(s.row_num), r.received_at + interval '1 minute', 'seed'
            FROM raw.file_receipts r JOIN staging.order_rows s USING (batch_id)
            GROUP BY r.batch_id, r.sha256, r.received_at
            """
        )
        cursor.execute(
            """
            INSERT INTO prod.daily_revenue (revenue_date, order_count, revenue)
            SELECT (order_ts AT TIME ZONE 'UTC')::date, count(*), sum(amount)
            FROM prod.orders GROUP BY 1
            """
        )
        cursor.execute(
            """
            INSERT INTO prod.customer_ltv (customer_id, order_count, lifetime_value)
            SELECT customer_id, count(*), sum(amount) FROM prod.orders GROUP BY customer_id
            """
        )
    return total_rows


def seed(connection: psycopg.Connection, traces_dir: Path) -> SeedResult:
    """Reset the seed-owned tables and rebuild the pipeline. `connection` must be ns_admin."""
    with TraceWriter(connection, traces_dir) as trace:
        trace.append(
            actor="seed",
            saw="seed requested",
            decided="reset the seed-owned tables, then rebuild the pipeline",
            tool="seed",
            args={"history_hours": HISTORY_HOURS},
        )
        with connection.transaction():
            connection.execute("TRUNCATE " + ", ".join(RESET_TABLES))  # noqa: S608
            _load_metadata(connection)
            customers = _load_customers(connection)
            orders = _load_history(connection)
            baseline_rows = learn_baselines(connection)
        trace.append(
            actor="seed",
            saw="history loaded through raw, staging and prod.orders",
            decided="seed complete",
            tool="seed",
            result={"batches": HISTORY_HOURS, "orders": orders, "customers": customers, "baseline_rows": baseline_rows},
        )
        return SeedResult(trace.run_id, HISTORY_HOURS, orders, customers)


def ensure_seeded(connection: psycopg.Connection, traces_dir: Path) -> bool:
    """Seed only if the database does not already hold this history. True if it had to seed.

    Baselines are derived from the published batches, so they are re-learned either way: cheap,
    deterministic, and it keeps them in step with the code that measures them."""
    if is_seeded(connection):
        learn_baselines(connection)
        return False
    seed(connection, traces_dir)
    return True
