"""SQL guardrails and the undo stack across a crash (judge findings H2, C5; D-029). Each test failed before its fix."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

from helpers import Connect
from nightshift.control.trace import read_file_events
from test_crash_resume import CHILD
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]


# ---------------------------------------------------------------- H2: the database refuses what the gate would


def test_publish_refuses_while_the_kill_switch_is_on_even_if_called_straight_from_sql(
    connect: Connect, seeded: None
) -> None:
    admin = connect("admin")
    agent = connect("agent")
    admin.execute("UPDATE control.flags SET value = 'on' WHERE name = 'kill_switch'")
    try:
        with pytest.raises(psycopg.errors.RaiseException, match="kill switch"):
            agent.execute("SELECT prod.publish_batch('orders_anything')")
    finally:
        admin.execute("UPDATE control.flags SET value = 'off' WHERE name = 'kill_switch'")
    with pytest.raises(psycopg.errors.RaiseException, match="not loaded|no receipt|unknown"):
        agent.execute("SELECT prod.publish_batch('orders_anything')")


def test_the_agent_role_cannot_backfill_a_closed_day_from_sql_but_the_control_role_can(
    connect: Connect, seeded: None
) -> None:
    agent, control = connect("agent"), connect("control")
    closed = "DATE '2020-01-01'"
    with pytest.raises(psycopg.errors.RaiseException, match="closed"):
        agent.execute(f"SELECT prod.backfill_downstream('daily_revenue', {closed})")
    with control.transaction(force_rollback=True):  # the approved path runs as the control plane
        assert control.execute(f"SELECT prod.backfill_downstream('daily_revenue', {closed})").fetchone()


def test_the_agent_role_may_still_backfill_a_day_inside_the_provisional_window(connect: Connect, seeded: None) -> None:
    agent = connect("agent")
    admin = connect("admin")
    newest = admin.execute("SELECT max(revenue_date) FROM prod.daily_revenue").fetchone()
    assert newest is not None
    with agent.transaction(force_rollback=True):
        assert agent.execute("SELECT prod.backfill_downstream('daily_revenue', %s)", (newest[0],)).fetchone()


def test_the_gate_and_the_auditor_agree_on_what_a_closed_day_is(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    """Both anchor on the newest published day, not the wall clock (a sandbox calendar runs ahead of the real one)."""
    rig = Rig(connect, tmp_path)
    state = rig.agent.executor.build_state()
    newest = rig.admin.execute("SELECT max(revenue_date) FROM prod.daily_revenue").fetchone()
    assert newest is not None and state.today == newest[0]


# ---------------------------------------------------------------- C5: the undo stack survives a crash


def test_a_resumed_incident_can_still_undo_the_steps_that_ran_before_the_crash(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    """Kill during the publish (the repair already ran), then make verification fail on resume: the repair is undone."""
    rig = Rig(connect, tmp_path)
    landed = rig.land("utf8_bom")
    target = landed.landing_files[0]
    script = tmp_path / "crash_agent.py"
    script.write_text(CHILD, encoding="utf-8")
    child = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(script), str(tmp_path), str(target), "publish_batch", "inside"],
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert child.returncode == 137, child.stderr[-400:]
    batch = target.stem
    derived_before = rig.admin.execute(
        "SELECT count(*) FROM staging.derived_files WHERE batch_id = %s", (batch,)
    ).fetchone()
    assert derived_before is not None and derived_before[0] >= 1, "the repair left a derived copy"
    # corrupt staging so that verification on resume fails
    rig.admin.execute("DELETE FROM staging.order_rows WHERE batch_id = %s AND row_num = 1", (batch,))
    outcome = rig.process(target)
    assert outcome.result == "escalated", outcome
    events = read_file_events(rig.agent.trace.path)[0]
    assert any(e.tool.startswith("undo_") and e.outcome != "error" for e in events), "an undo ran after the restart"
    derived_after = rig.admin.execute(
        "SELECT count(*) FROM staging.derived_files WHERE batch_id = %s", (batch,)
    ).fetchone()
    assert derived_after is not None and derived_after[0] == 0, "the pre-crash derived copy was undone, not orphaned"
