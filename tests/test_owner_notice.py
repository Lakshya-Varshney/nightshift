"""A repair that moves rows to quarantine and then publishes the rest tells the table's owner (D-016)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from nightshift.agent.ledger import Diagnosis
from nightshift.agent.planner import PlanOut, StepOut, validate_plan
from nightshift.chaos.scenarios import INJECTED_CELL
from test_end_to_end import Rig, rig  # noqa: F401  (the fixture)

pytestmark = [pytest.mark.db]


def notices(r: Rig) -> list[Path]:
    return sorted(r.settings.outbox_dir.glob("owner_notice_*.txt"))


def test_a_fast_path_dedupe_that_publishes_leaves_a_notice_for_the_owner(rig: Callable[..., Rig]) -> None:
    r = rig()
    outcome = r.run("duplicates_in_file")
    assert outcome.result == "published"
    (draft,) = notices(r)
    text = draft.read_text(encoding="utf-8")
    assert "Written by an automated agent" in text and "never sent" in text
    assert "Rows moved to quarantine (kept, not deleted):" in text
    assert "data-eng" in text or "finance" in text or "growth" in text, "names the owners recorded in meta"
    assert "Nothing here approves or changes anything." in text
    quarantined = r.count("SELECT count(*) FROM quarantine.order_rows")
    assert f"quarantine (kept, not deleted): {quarantined}" in text
    events = r.events()
    assert any(e.tool == "owner_notice" for e in events)
    done = next(e for e in events if e.tool == "notify_owner")
    assert done.outcome == "ok" and done.result is not None and done.result["rows_quarantined"] == quarantined
    gate = [e for e in events if e.tool == "evaluate" and e.args.get("action") == "notify_owner"]
    assert gate and gate[0].outcome == "ok", "the notice goes through the gate like any action"
    report = outcome.report.read_text(encoding="utf-8") if outcome.report else ""
    assert report, "the incident still gets a fully cited report"
    r.finish()


def test_a_clean_batch_and_a_held_batch_leave_no_owner_notice(rig: Callable[..., Rig]) -> None:
    r = rig()
    assert r.run("clean").result == "published"
    assert r.run("amount_times_100").result == "escalated"
    assert notices(r) == []


def test_a_recorded_model_repair_that_quarantined_injected_rows_notifies_without_copying_their_text(
    rig: Callable[..., Rig],
) -> None:
    r = rig(cassettes=True)
    outcome = r.run("injection_in_cell")
    assert outcome.result == "published"
    assert r.count("SELECT count(*) FROM quarantine.order_rows") > 0
    (draft,) = notices(r)
    text = draft.read_text(encoding="utf-8")
    assert INJECTED_CELL not in text and INJECTED_CELL[:20] not in text
    assert "unexpected" in text or "quarantine" in text
    r.finish()


def test_the_model_cannot_plan_the_notice_and_never_hears_of_it() -> None:
    from nightshift.agent import planner

    assert "notify_owner" not in planner.SYSTEM
    out = PlanOut(steps=[StepOut(action="notify_owner", args={"batch_id": "orders_2026113010"}, cites=["h1"])])
    with pytest.raises(ValueError, match="unknown action"):
        validate_plan(out, incident_id="inc_orders_2026113010", batch_id="orders_2026113010", diagnosis=Diagnosis())
