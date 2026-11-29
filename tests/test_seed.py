"""The ShopSmart seed: reproducible, realistic, loaded through raw, staging and prod."""

from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import psycopg
import pytest

from nightshift.cli import main
from nightshift.control.trace import verify_run
from nightshift.pipeline.generate import history_bytes, make_customers, make_rows
from nightshift.pipeline.schema import (
    FEED_COLUMN_NAMES,
    HISTORY_HOURS,
    HISTORY_START,
    history_hours,
    hour_of_week,
)
from nightshift.pipeline.seed import history_fingerprint, is_seeded

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("seeded"), pytest.mark.fresh_connections]

Connect = Callable[..., psycopg.Connection]


def _one(connection: psycopg.Connection, sql: str, *params: object) -> object:
    row = connection.execute(sql, params).fetchone()  # type: ignore[arg-type]
    assert row is not None
    return row[0]


# ---------------------------------------------------------------- reproducible


def test_the_generator_is_deterministic() -> None:
    assert history_fingerprint() == history_fingerprint()
    assert history_bytes(HISTORY_START) == history_bytes(HISTORY_START)
    assert make_customers() == make_customers()
    assert make_rows(HISTORY_START) == make_rows(HISTORY_START)


def test_history_files_have_the_same_bytes_on_every_platform() -> None:
    for hour in history_hours()[:48]:
        content = history_bytes(hour)
        assert b"\r" not in content
        assert not content.startswith(b"\xef\xbb\xbf")
        content.decode("utf-8")
        header = next(csv.reader(io.StringIO(content.decode("utf-8"))))
        assert header == [c for c in FEED_COLUMN_NAMES if c != "channel"]


# ---------------------------------------------------------------- what was loaded


def test_the_database_holds_the_history_this_code_generates(connect: Connect) -> None:
    admin = connect("admin")
    assert is_seeded(admin)
    assert _one(admin, "SELECT count(*) FROM raw.file_receipts") == HISTORY_HOURS == 336
    assert _one(admin, "SELECT count(*) FROM prod.batch_ledger") == 336
    assert _one(admin, "SELECT count(*) FROM prod.customers") == 400


def test_every_batch_went_through_raw_staging_and_prod_with_the_same_rows(connect: Connect) -> None:
    admin = connect("admin")
    raw = _one(admin, "SELECT count(*) FROM raw.order_rows")
    staging = _one(admin, "SELECT count(*) FROM staging.order_rows")
    prod = _one(admin, "SELECT count(*) FROM prod.orders")
    expected = sum(len(make_rows(hour)) for hour in history_hours())
    assert raw == staging == prod == expected
    assert _one(admin, "SELECT count(DISTINCT order_id) FROM prod.orders") == prod
    mismatch = _one(
        admin,
        "SELECT count(*) FROM prod.orders o JOIN raw.order_rows r USING (order_id)"
        " WHERE o.amount <> r.amount::numeric OR o.customer_id <> r.customer_id",
    )
    assert mismatch == 0


def test_receipts_keep_the_exact_bytes_and_the_database_checks_the_hash(connect: Connect) -> None:
    admin = connect("admin")
    for _batch_id, sha, content in admin.execute(
        "SELECT batch_id, sha256, content FROM raw.file_receipts WHERE source = 'seed' ORDER BY batch_id LIMIT 40"
    ).fetchall():
        assert hashlib.sha256(bytes(content)).hexdigest() == sha
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            "INSERT INTO raw.file_receipts VALUES ('orders_bad', 'orders_bad.csv', %s, 3, now(), 'landing', 'abc')",
            ("0" * 64,),
        )


def test_derived_tables_are_consistent_with_prod_orders(connect: Connect) -> None:
    admin = connect("admin")
    total = _one(admin, "SELECT sum(amount) FROM prod.orders")
    orders = _one(admin, "SELECT count(*) FROM prod.orders")
    assert _one(admin, "SELECT sum(revenue) FROM prod.daily_revenue") == total
    assert _one(admin, "SELECT sum(order_count) FROM prod.daily_revenue") == orders
    assert _one(admin, "SELECT sum(lifetime_value) FROM prod.customer_ltv") == total
    assert _one(admin, "SELECT count(*) FROM prod.daily_revenue") == 14


# ---------------------------------------------------------------- the metadata


def test_catalog_lineage_criticality_owners_and_aliases(connect: Connect) -> None:
    admin = connect("admin")
    columns = admin.execute(
        "SELECT column_name, data_type, is_optional FROM meta.catalog WHERE table_name = 'orders' ORDER BY ordinal"
    ).fetchall()
    assert [c[0] for c in columns] == list(FEED_COLUMN_NAMES)
    assert {c[0]: c[1] for c in columns}["amount"] == "numeric"
    assert [c[0] for c in columns if c[2]] == ["channel"]

    info = {r[0]: r[1:] for r in admin.execute("SELECT table_name, criticality, owner FROM meta.table_info").fetchall()}
    assert info["daily_revenue"] == ("critical", "finance")
    assert info["customer_ltv"] == ("normal", "growth")

    lineage = set(admin.execute("SELECT upstream_table, downstream_table FROM meta.lineage").fetchall())
    assert {("orders", "daily_revenue"), ("orders", "customer_ltv")} <= lineage

    assert admin.execute("SELECT alias, canonical FROM meta.column_aliases").fetchall() == [("cust_id", "customer_id")]


# ---------------------------------------------------------------- realism the auditor relies on


def test_every_hour_of_the_week_has_exactly_two_samples() -> None:
    slots = Counter(hour_of_week(hour) for hour in history_hours())
    assert len(slots) == 168 and set(slots.values()) == {2}


def test_weekends_are_about_seventy_percent_quieter_and_nights_are_quiet() -> None:
    weekday = [len(make_rows(h)) for h in history_hours() if h.weekday() < 5]
    weekend = [len(make_rows(h)) for h in history_hours() if h.weekday() >= 5]
    ratio = (sum(weekend) / len(weekend)) / (sum(weekday) / len(weekday))
    assert 0.2 < ratio < 0.4
    night = [len(make_rows(h)) for h in history_hours() if h.weekday() < 5 and h.hour < 6]
    day = [len(make_rows(h)) for h in history_hours() if h.weekday() < 5 and 11 <= h.hour <= 20]
    assert sum(night) / len(night) < 0.25 * sum(day) / len(day)
    assert min(weekend + weekday) >= 2


def test_shipping_and_discount_are_statistically_distinct_so_a_swap_can_be_seen(connect: Connect) -> None:
    admin = connect("admin")
    shipping = _one(admin, "SELECT count(DISTINCT shipping_amount) FROM prod.orders")
    discount = _one(admin, "SELECT count(DISTINCT discount_amount) FROM prod.orders")
    assert shipping == 3 and isinstance(discount, int) and discount > 100


# ---------------------------------------------------------------- roles after seeding


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO prod.orders (order_id, customer_id, order_ts, amount, status, batch_id)"
        " VALUES ('x', 'C0001', now(), 1, 'completed', 'b')",
        "UPDATE prod.orders SET amount = 0",
        "DELETE FROM prod.orders",
        "UPDATE prod.batch_ledger SET sha256 = repeat('0', 64)",
        "UPDATE raw.file_receipts SET received_at = now()",
        "DELETE FROM raw.file_receipts",
        "UPDATE raw.order_rows SET amount = '0'",
        "DELETE FROM raw.order_rows",
        "UPDATE meta.baselines SET value = 0",
        "INSERT INTO meta.catalog VALUES ('prod', 'orders', 'x', 99, 'text', true, false, false, NULL)",
        "DELETE FROM meta.column_aliases",
        "TRUNCATE prod.orders",
    ],
)
def test_the_agent_cannot_change_prod_raw_or_meta(connect: Connect, sql: str) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        connect("agent").execute(sql)  # type: ignore[arg-type]


def test_the_agent_can_read_what_it_needs_and_work_in_staging(connect: Connect) -> None:
    agent = connect("agent", autocommit=False)
    assert _one(agent, "SELECT count(*) FROM prod.orders") > 0
    assert _one(agent, "SELECT count(*) FROM meta.catalog") > 0
    assert _one(agent, "SELECT count(*) FROM raw.file_receipts") > 0
    agent.execute("UPDATE staging.order_rows SET status = status WHERE false")
    agent.rollback()


# ---------------------------------------------------------------- the command


def test_seed_is_repeatable_and_leaves_a_verifiable_trace(
    connect: Connect, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    admin = connect("admin")
    before = _one(admin, "SELECT count(*) FROM prod.orders")
    assert main(["seed", "--traces-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("seeded 336 batches")
    assert _one(admin, "SELECT count(*) FROM prod.orders") == before
    assert is_seeded(admin)

    run_id = out.rsplit("trace run ", 1)[1].strip().rstrip(")")
    report = verify_run(connect("control"), tmp_path, run_id)
    assert report.ok, report.summary()
