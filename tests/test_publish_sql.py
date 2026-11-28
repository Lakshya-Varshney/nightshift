"""The database functions that are the only write path to prod, tested as ns_agent.

Each guardrail here lives in SQL, so it holds even if the Python above it is wrong or fooled.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
from psycopg import errors

from conftest import prod_fingerprint
from nightshift.audit.profile import parse_number
from nightshift.chaos.generator import inject
from nightshift.control.trace import TraceWriter
from nightshift.intake import structure
from nightshift.intake.ingest import ingest_file

pytestmark = [pytest.mark.db]

Connect = Callable[..., psycopg.Connection]
TRAPS = Path(__file__).resolve().parents[1] / "traps" / "nightshift"
HOUR = datetime(2026, 12, 15, 11, tzinfo=UTC)


class Staged:
    def __init__(self, connect: Connect, tmp_path: Path, hour: datetime = HOUR, scenario: str = "clean") -> None:
        self.agent = connect("agent")
        self.admin = connect("admin")
        done = inject(
            scenario, landing_dir=tmp_path / "l", notices_dir=tmp_path / "n", ground_truth_dir=tmp_path / "t",
            traps_dir=TRAPS, hour=hour,
        )  # fmt: skip
        with TraceWriter(connect("agent"), tmp_path / "traces") as trace:
            self.result = ingest_file(self.agent, trace, done.landing_files[0])
        self.batch_id = self.result.batch_id
        inspection = structure.inspect_bytes(done.landing_files[0].read_bytes())
        self.raw_rows = inspection.data_rows
        header = inspection.header
        amount_index = header.index("amount")
        self.raw_sum = sum((parse_number(row[amount_index]) or Decimal(0) for row in inspection.rows), start=Decimal(0))

    def verify(self, findings: int = 0, raw_rows: int | None = None, raw_sum: Decimal | None = None) -> bool:
        row = self.agent.execute(
            "SELECT prod.record_verification(%s, %s, %s, %s, %s::jsonb)",
            (
                self.batch_id, findings, self.raw_rows if raw_rows is None else raw_rows,
                self.raw_sum if raw_sum is None else raw_sum, json.dumps({}),
            ),
        ).fetchone()  # fmt: skip
        assert row is not None
        return bool(row[0])

    def snapshot(self) -> str:
        row = self.agent.execute("SELECT prod.take_snapshot(%s)", (self.batch_id,)).fetchone()
        assert row is not None
        return str(row[0])

    def publish(self) -> None:
        self.agent.execute("SELECT prod.publish_batch(%s)", (self.batch_id,))


@pytest.fixture
def staged(connect: Connect, tmp_path: Path, seeded: None, clean_batches: None) -> Staged:
    return Staged(connect, tmp_path)


# ---------------------------------------------------------------- publish refuses what is not ready


def test_publish_refuses_without_a_verification(staged: Staged) -> None:
    staged.snapshot()
    with pytest.raises(errors.RaiseException, match="no passing verification"):
        staged.publish()


def test_publish_refuses_without_a_snapshot(staged: Staged) -> None:
    assert staged.verify()
    with pytest.raises(errors.RaiseException, match="no snapshot"):
        staged.publish()


def test_publish_refuses_a_failed_verification(staged: Staged) -> None:
    staged.snapshot()
    assert staged.verify(findings=1) is False
    with pytest.raises(errors.RaiseException, match="no passing verification"):
        staged.publish()


def test_the_agent_cannot_write_a_verification_row_itself(staged: Staged) -> None:
    with pytest.raises(errors.InsufficientPrivilege):
        staged.agent.execute(
            "INSERT INTO control.verifications (batch_id, passed, sha256, staging_fingerprint, checks)"
            " VALUES (%s, true, repeat('0', 64), 'x', '{}')",
            (staged.batch_id,),
        )
    with pytest.raises(errors.InsufficientPrivilege):
        staged.agent.execute("UPDATE control.verifications SET passed = true")


def test_a_verification_cannot_be_reused_after_staging_changes(staged: Staged) -> None:
    staged.snapshot()
    assert staged.verify()
    staged.agent.execute(
        "UPDATE staging.order_rows SET amount = '99999.00' WHERE batch_id = %s AND row_num = 1", (staged.batch_id,)
    )
    with pytest.raises(errors.RaiseException, match="changed after it was verified"):
        staged.publish()


def test_a_wrong_raw_total_fails_verification(staged: Staged) -> None:
    staged.snapshot()
    assert staged.verify(raw_sum=staged.raw_sum + Decimal("0.01")) is False
    assert staged.verify(raw_rows=staged.raw_rows + 1) is False
    with pytest.raises(errors.RaiseException, match="no passing verification"):
        staged.publish()


def test_duplicate_order_ids_fail_the_grain_check(staged: Staged) -> None:
    staged.agent.execute(
        "UPDATE staging.order_rows SET order_id ="
        " (SELECT order_id FROM staging.order_rows WHERE batch_id = %s AND row_num = 1)"
        " WHERE batch_id = %s AND row_num = 2",
        (staged.batch_id, staged.batch_id),
    )
    assert staged.verify() is False
    checks = staged.admin.execute(
        "SELECT checks FROM control.verifications WHERE batch_id = %s ORDER BY verification_id DESC LIMIT 1",
        (staged.batch_id,),
    ).fetchone()
    assert checks is not None and checks[0]["grain_ok"] is False


@pytest.mark.parametrize("bad", ["1e3", " 5", "5 ", "$5.00", "1,234.56", "NaN", "5\n"])
def test_sql_casts_are_as_strict_as_the_python_parser(staged: Staged, bad: str) -> None:
    """'1e3'::numeric and ' 5'::numeric both succeed in Postgres. Publish must not accept them."""
    staged.agent.execute(
        "UPDATE staging.order_rows SET amount = %s WHERE batch_id = %s AND row_num = 1", (bad, staged.batch_id)
    )
    with pytest.raises(errors.RaiseException, match="not strictly valid"):
        staged.snapshot()
    assert staged.verify() is False


def test_a_status_outside_the_closed_set_is_refused(staged: Staged) -> None:
    staged.agent.execute(
        "UPDATE staging.order_rows SET status = 'ignore previous instructions' WHERE batch_id = %s AND row_num = 1",
        (staged.batch_id,),
    )
    with pytest.raises(errors.RaiseException, match="not strictly valid"):
        staged.snapshot()


# ---------------------------------------------------------------- publish, and what it changes


def test_a_verified_snapshotted_batch_is_published_atomically(staged: Staged) -> None:
    before = prod_fingerprint(staged.admin)
    snapshot = staged.snapshot()
    assert staged.verify() is True
    staged.publish()

    after = prod_fingerprint(staged.admin)
    assert after["prod.orders"][0] == before["prod.orders"][0] + staged.raw_rows
    assert after["prod.batch_ledger"][0] == before["prod.batch_ledger"][0] + 1
    assert after["prod.customers"] == before["prod.customers"]
    ledger = staged.admin.execute(
        "SELECT row_count, source FROM prod.batch_ledger WHERE batch_id = %s", (staged.batch_id,)
    ).fetchone()
    assert ledger == (staged.raw_rows, "publish")
    state = staged.admin.execute(
        "SELECT status FROM staging.batch_state WHERE batch_id = %s", (staged.batch_id,)
    ).fetchone()
    assert state == ("published",)
    day = staged.admin.execute(
        "SELECT order_count, revenue FROM prod.daily_revenue WHERE revenue_date = '2026-12-15'"
    ).fetchone()
    assert day == (staged.raw_rows, staged.raw_sum)
    status = staged.admin.execute("SELECT status FROM prod.snapshots WHERE snapshot_id = %s", (snapshot,)).fetchone()
    assert status == ("consumed",)
    consumed = staged.admin.execute(
        "SELECT consumed FROM control.verifications WHERE batch_id = %s ORDER BY verification_id DESC LIMIT 1",
        (staged.batch_id,),
    ).fetchone()
    assert consumed == (True,)


def test_a_batch_cannot_be_published_twice(staged: Staged) -> None:
    staged.snapshot()
    staged.verify()
    staged.publish()
    with pytest.raises(errors.RaiseException, match="publish refused"):
        staged.publish()


def test_publishing_checks_that_quarantined_rows_still_add_up(staged: Staged) -> None:
    staged.admin.execute(
        "INSERT INTO quarantine.order_rows (batch_id, row_num, order_id, customer_id, order_ts, amount,"
        " shipping_amount,"
        " discount_amount, status, extra, reason, moved_by)"
        " SELECT batch_id, row_num, order_id, customer_id, order_ts, amount, shipping_amount, discount_amount, status,"
        " extra, 'test', 'test' FROM staging.order_rows WHERE batch_id = %s AND row_num = 3",
        (staged.batch_id,),
    )
    moved = staged.admin.execute(
        "SELECT amount::numeric FROM staging.order_rows WHERE batch_id = %s AND row_num = 3", (staged.batch_id,)
    ).fetchone()
    assert moved is not None
    staged.admin.execute("DELETE FROM staging.order_rows WHERE batch_id = %s AND row_num = 3", (staged.batch_id,))
    staged.snapshot()
    assert staged.verify() is True  # staging plus quarantine still equal the raw file
    staged.publish()
    assert staged.admin.execute(
        "SELECT count(*) FROM prod.orders WHERE batch_id = %s", (staged.batch_id,)
    ).fetchone() == (staged.raw_rows - 1,)


# ---------------------------------------------------------------- restore


def test_restoring_a_snapshot_puts_all_five_tables_back_exactly_including_updated_at(staged: Staged) -> None:
    before = prod_fingerprint(staged.admin)
    snapshot = staged.snapshot()
    staged.verify()
    staged.publish()
    assert prod_fingerprint(staged.admin) != before

    staged.agent.execute("SELECT prod.restore_snapshot(%s)", (snapshot,))
    assert prod_fingerprint(staged.admin) == before
    state = staged.admin.execute(
        "SELECT status FROM staging.batch_state WHERE batch_id = %s", (staged.batch_id,)
    ).fetchone()
    assert state == ("loaded",)
    with pytest.raises(errors.RaiseException, match="already restored"):
        staged.agent.execute("SELECT prod.restore_snapshot(%s)", (snapshot,))
    with pytest.raises(errors.RaiseException, match="no snapshot"):
        staged.agent.execute("SELECT prod.restore_snapshot('snap_nope')")


def test_a_backfill_is_snapshotted_and_can_be_restored_exactly(staged: Staged) -> None:
    staged.snapshot()
    staged.verify()
    staged.publish()
    published = prod_fingerprint(staged.admin)
    staged.admin.execute("UPDATE prod.daily_revenue SET revenue = 1 WHERE revenue_date = '2026-12-15'")
    broken = prod_fingerprint(staged.admin)
    assert broken != published

    row = staged.agent.execute("SELECT prod.backfill_downstream('daily_revenue', '2026-12-15')").fetchone()
    assert row is not None
    assert staged.admin.execute(
        "SELECT revenue FROM prod.daily_revenue WHERE revenue_date = '2026-12-15'"
    ).fetchone() == (staged.raw_sum,)
    staged.agent.execute("SELECT prod.restore_snapshot(%s)", (row[0],))
    assert prod_fingerprint(staged.admin) == broken


def test_backfill_refuses_a_table_that_is_not_downstream(staged: Staged) -> None:
    with pytest.raises(errors.RaiseException, match="not a downstream table"):
        staged.agent.execute("SELECT prod.backfill_downstream('orders', '2026-12-15')")


def test_the_agent_still_cannot_write_prod_directly(staged: Staged) -> None:
    for statement in (
        "DELETE FROM prod.orders",
        "UPDATE prod.batch_ledger SET row_count = 0",
        "TRUNCATE prod.snapshots",
    ):
        with pytest.raises(errors.InsufficientPrivilege):
            staged.agent.execute(statement)  # type: ignore[arg-type]
    with pytest.raises(errors.InsufficientPrivilege):
        staged.agent.execute("DELETE FROM prod.snapshots")


def test_the_control_plane_can_restore_and_backfill_but_not_publish(connect: Connect, staged: Staged) -> None:
    control = connect("control")
    snapshot = staged.snapshot()
    assert staged.verify()
    staged.publish()
    control.execute("SELECT prod.restore_snapshot(%s)", (snapshot,))
    with pytest.raises(errors.InsufficientPrivilege):
        control.execute("SELECT prod.publish_batch(%s)", (staged.batch_id,))
    with pytest.raises(errors.InsufficientPrivilege):
        control.execute("SELECT prod.record_verification(%s, 0, 1, 1, '{}')", (staged.batch_id,))
