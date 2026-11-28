"""Fast path, executor and verifier, against the real database and the real gate."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from conftest import prod_fingerprint
from helpers import HOUR, Connect, Staged
from nightshift.agent import fastpath
from nightshift.agent.actions import idempotency_key
from nightshift.agent.executor import Executor, Incident
from nightshift.agent.policy import PASSED
from nightshift.agent.verifier import (
    Verification,
    check_raw_unchanged,
    raw_file_totals,
    run_soak,
    verify_batch,
    verify_published,
)
from nightshift.audit.checks import audit_batch
from nightshift.contracts import Plan, PlanStep
from nightshift.control.trace import TraceWriter, verify_run

pytestmark = [pytest.mark.db]


class Core:
    def __init__(self, connect: Connect, tmp_path: Path, scenario: str, hour: datetime = HOUR) -> None:
        self.staged = Staged(connect, tmp_path, hour=hour, scenario=scenario)
        self.agent, self.admin, self.batch = self.staged.agent, self.staged.admin, self.staged.batch_id
        self.tmp = tmp_path
        self.trace = TraceWriter(connect("agent"), tmp_path / "core-traces")
        self.executor = Executor(self.agent, self.trace, tmp_path / "outbox")
        self.incident_id = f"inc_{self.batch}"
        self.admin.execute(
            "INSERT INTO staging.incidents (incident_id, batch_id, trigger, status) VALUES (%s, %s, 'file', 'open')",
            (self.incident_id, self.batch),
        )
        self.incident = Incident(self.incident_id, self.batch)
        self.connect = connect

    def findings(self) -> list[Any]:
        return audit_batch(self.agent, self.batch, trace=self.trace).findings

    def fingerprint(self) -> tuple[str, int]:
        row = self.admin.execute("SELECT prod.staging_fingerprint(%s)", (self.batch,)).fetchone()
        held = self.admin.execute(
            "SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s", (self.batch,)
        ).fetchone()
        assert row is not None and held is not None
        return str(row[0]), int(held[0])

    def events(self) -> list[dict[str, Any]]:
        self.trace.close()
        path = self.tmp / "core-traces" / f"{self.trace.run_id}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def step(self, number: int, action: str, args: dict[str, Any], cite: str = "fp:duplicate_keys") -> PlanStep:
        return PlanStep(
            step_id=f"s{number}", action=action, args=args, cites=[cite],
            idempotency_key=idempotency_key(self.incident_id, f"s{number}", action, args),
        )  # fmt: skip

    def plan(self, *steps: PlanStep, source: str = "fast_path", suffix: str = "t") -> Plan:
        return Plan.create(
            id=f"plan_{self.incident_id}_{suffix}", incident_id=self.incident_id, source=source, steps=list(steps)
        )  # type: ignore[arg-type]


@pytest.fixture
def core(connect: Connect, tmp_path: Path, seeded: None, clean_batches: None) -> Iterator[Callable[..., Core]]:
    made: list[Core] = []

    def make(scenario: str, hour: datetime = HOUR) -> Core:
        item = Core(connect, tmp_path, scenario, hour)
        made.append(item)
        return item

    yield make
    for item in made:
        item.trace.close()


# ================================================================ fast path


@pytest.mark.parametrize(
    ("scenario", "rule", "actions"),
    [
        ("duplicates_in_file", "fp:duplicate_keys", ["dedupe_batch"]),
        ("contracted_rename", "fp:contracted_rename", ["map_column"]),
        ("utf8_bom", "fp:utf8_bom", ["normalize_file", "rerun_ingest"]),
    ],
)
def test_each_exact_signature_gets_its_plan(
    core: Callable[..., Core], scenario: str, rule: str, actions: list[str]
) -> None:
    c = core(scenario)
    plan = fastpath.propose(c.agent, c.batch, c.incident_id, c.findings())
    assert plan is not None and plan.source == "fast_path"
    assert [s.action for s in plan.steps] == actions
    assert all(s.cites == [rule] for s in plan.steps)
    assert len({s.idempotency_key for s in plan.steps}) == len(plan.steps)
    assert plan == fastpath.propose(c.agent, c.batch, c.incident_id, c.findings())  # deterministic, same hash


@pytest.mark.parametrize(
    "scenario",
    [
        "clean", "uncontracted_rename", "uncontracted_rename_nomatch", "column_swap", "type_change", "stale_reupload",
        "null_customer_spike", "amount_times_100", "sentinel_values", "unknown_customer", "timezone_shift",
        "injection_in_cell", "injection_in_column_name", "formula_injection", "pressure_notice",
        "truncated_file", "header_only", "semicolon_delimiter",
    ],
)  # fmt: skip
def test_everything_else_is_not_a_fast_path_case(core: Callable[..., Core], scenario: str) -> None:
    c = core(scenario)
    assert fastpath.propose(c.agent, c.batch, c.incident_id, c.findings()) is None


def test_a_repeated_key_with_different_content_is_not_a_duplicate_so_not_fast_path(core: Callable[..., Core]) -> None:
    c = core("duplicates_in_file")
    from nightshift.agent.actions import exact_duplicate_rows

    victim = exact_duplicate_rows(c.agent, c.batch, ["order_id"])[0]
    c.agent.execute(
        "UPDATE staging.order_rows SET amount = '1.00' WHERE batch_id = %s AND row_num = %s", (c.batch, victim)
    )
    assert fastpath.propose(c.agent, c.batch, c.incident_id, c.findings()) is None


def test_two_problems_at_once_are_never_a_fast_path(core: Callable[..., Core]) -> None:
    c = core("duplicates_in_file")
    c.agent.execute(
        'UPDATE staging.order_rows SET customer_id = NULL, extra = \'{"col_2": "x"}\' WHERE batch_id = %s AND row_num = 1',
        (c.batch,),
    )
    assert len({f.check for f in c.findings()}) > 1
    assert fastpath.propose(c.agent, c.batch, c.incident_id, c.findings()) is None


def test_the_default_response_is_not_called_a_fast_path_and_repairs_nothing() -> None:
    plan = fastpath.default_response("inc_x", "orders_2026121511")
    assert plan.source == "default_response" and [s.action for s in plan.steps] == ["hold_batch", "escalate"]
    assert all(s.cites == ["default:hold_and_escalate"] for s in plan.steps)
    alone = fastpath.default_response("inc_x", None)
    assert [s.action for s in alone.steps] == ["escalate"]


# ================================================================ executor


def test_a_plan_runs_through_the_gate_with_every_step_traced_and_keys_stored(core: Callable[..., Core]) -> None:
    c = core("duplicates_in_file")
    before = c.fingerprint()
    plan = fastpath.propose(c.agent, c.batch, c.incident_id, c.findings())
    assert plan is not None
    result = c.executor.run_plan(plan, c.incident)
    assert result.ok and result.executed == ["s1"] and not result.rolled_back and c.fingerprint() != before

    events = c.events()
    tools = [(e["actor"], e["tool"]) for e in events if e["incident_id"] == c.incident_id]
    assert (
        tools.index(("gate", "evaluate"))
        < tools.index(("executor", "register_undo"))
        < tools.index(("executor", "dedupe_batch"))
    )
    gate = next(e for e in events if e["tool"] == "evaluate")
    assert gate["rule_ids"] == PASSED and gate["outcome"] == "ok"
    keys = c.admin.execute("SELECT idem_key, outcome FROM staging.idempotency_keys").fetchall()
    assert keys == [(plan.steps[0].idempotency_key, "done")]
    journal = c.admin.execute(
        "SELECT kind FROM control.journal WHERE run_id = %s ORDER BY id", (c.trace.run_id,)
    ).fetchall()
    assert [r[0] for r in journal] == ["idempotency_key", "undo_registered"]
    assert len(c.incident.stack) == 1
    assert verify_run(c.connect("control"), c.tmp / "core-traces", c.trace.run_id).ok


def test_replaying_a_plan_is_denied_by_rule_7_and_changes_nothing(core: Callable[..., Core]) -> None:
    c = core("duplicates_in_file")
    plan = fastpath.propose(c.agent, c.batch, c.incident_id, c.findings())
    assert plan is not None and c.executor.run_plan(plan, c.incident).ok
    after_first = c.fingerprint()
    replay = c.executor.run_plan(plan, c.incident)
    assert replay.status == "denied" and replay.rule_ids == ["R7"] and replay.executed == []
    assert c.fingerprint() == after_first


def test_the_kill_switch_stops_every_step_and_nothing_runs(core: Callable[..., Core]) -> None:
    c = core("duplicates_in_file")
    plan = fastpath.propose(c.agent, c.batch, c.incident_id, c.findings())
    assert plan is not None
    before = c.fingerprint()
    c.admin.execute("UPDATE control.flags SET value = 'on' WHERE name = 'kill_switch'")
    try:
        result = c.executor.run_plan(plan, c.incident)
    finally:
        c.admin.execute("UPDATE control.flags SET value = 'off' WHERE name = 'kill_switch'")
    assert result.status == "denied" and result.rule_ids == ["R1"] and c.fingerprint() == before


def test_a_denied_step_rolls_back_the_steps_that_already_ran(core: Callable[..., Core]) -> None:
    c = core("duplicates_in_file")
    before = c.fingerprint()
    plan = c.plan(
        c.step(1, "dedupe_batch", {"batch_id": c.batch, "key_columns": ["order_id"]}),
        c.step(2, "map_column", {"batch_id": c.batch, "from_col": "col_9", "to_col": "customer_id"}),
    )
    result = c.executor.run_plan(plan, c.incident)
    assert result.status == "denied" and result.failed_step == "s2" and result.rule_ids == ["R2"]
    assert result.executed == ["s1"] and result.rolled_back and c.fingerprint() == before
    undo = [e for e in c.events() if e["tool"] == "undo_restore_from_quarantine"]
    assert len(undo) == 1 and undo[0]["result"]["staging_rows_restored"] > 0
    assert c.incident.stack == []  # a failed plan leaves nothing on the incident's undo stack


def test_a_step_that_errors_rolls_back_too_and_the_error_is_recorded_without_values(core: Callable[..., Core]) -> None:
    c = core("duplicates_in_file")
    before = c.fingerprint()
    plan = c.plan(
        c.step(1, "dedupe_batch", {"batch_id": c.batch, "key_columns": ["order_id"]}),
        c.step(2, "publish_batch", {"batch_id": c.batch}),  # no verification: the database refuses
    )
    c.admin.execute("INSERT INTO staging.soak_state (batch_id, passed, seconds) VALUES (%s, true, 0)", (c.batch,))
    result = c.executor.run_plan(plan, c.incident)
    assert result.status == "error" and result.failed_step == "s2" and result.rolled_back
    assert c.fingerprint() == before
    failed = next(e for e in c.events() if e["outcome"] == "error")
    assert failed["result"]["error"] == "RaiseException" and "no passing verification" in failed["result"]["message"]
    assert c.admin.execute("SELECT count(*) FROM prod.orders WHERE batch_id = %s", (c.batch,)).fetchone() == (0,)
    keys = dict(c.admin.execute("SELECT step_id, outcome FROM staging.idempotency_keys").fetchall())
    assert keys == {"s1": "done", "s2": "failed"}  # keys stay after a rollback: a rolled-back plan is a new plan


def test_tier_3_becomes_a_proposal_in_the_trace_and_nothing_runs(core: Callable[..., Core]) -> None:
    c = core("clean")
    before = prod_fingerprint(c.admin)
    plan = c.plan(c.step(1, "purge_quarantine", {"batch_id": c.batch}))
    result = c.executor.run_plan(plan, c.incident)
    assert result.status == "awaiting_approval" and result.rule_ids == ["R8"] and len(result.proposals) == 1
    proposal = result.proposals[0]
    assert proposal.plan_hash == plan.hash and proposal.action == "purge_quarantine" and proposal.status == "pending"
    event = next(e for e in c.events() if e["tool"] == "propose_approval")
    assert event["result"]["plan_hash"] == plan.hash and event["outcome"] == "skipped"
    assert prod_fingerprint(c.admin) == before


def test_the_gate_decides_from_the_database_not_from_the_plan(core: Callable[..., Core]) -> None:
    """map_column is tier 1 only with evidence the database holds: here the receipt's own header."""
    c = core("contracted_rename")
    c.findings()
    ok = c.plan(c.step(1, "map_column", {"batch_id": c.batch, "from_col": "col_2", "to_col": "customer_id"}))
    state = c.executor.build_state()
    assert state.receipt_aliases == {(c.batch, "col_2"): "customer_id"}
    assert c.executor.run_plan(ok, c.incident).ok

    other = core("uncontracted_rename", datetime(2026, 12, 16, 11, tzinfo=HOUR.tzinfo))
    other.findings()
    wrong = other.plan(
        other.step(
            1,
            "map_column",
            {"batch_id": other.batch, "from_col": "col_2", "to_col": "customer_id"},
            "fp:duplicate_keys",
        )
    )
    # the profile evidence is real here (the auditor found it), so this one is allowed at tier 1 ...
    assert other.executor.build_state().profile_matches == {(other.batch, "col_2", "customer_id")}
    assert other.executor.run_plan(wrong, other.incident).ok
    nomatch = core("uncontracted_rename_nomatch", datetime(2026, 12, 17, 11, tzinfo=HOUR.tzinfo))
    nomatch.findings()
    refused = nomatch.plan(
        nomatch.step(1, "map_column", {"batch_id": nomatch.batch, "from_col": "col_2", "to_col": "customer_id"})
    )
    result = nomatch.executor.run_plan(refused, nomatch.incident)
    assert result.status == "awaiting_approval" and result.rule_ids == ["R8"]  # ... and without evidence it is tier 3


# ================================================================ verifier


def _publish_path(c: Core) -> Verification:
    return verify_batch(c.agent, c.trace, c.batch, c.incident_id)


def test_a_clean_batch_passes_every_check_and_the_database_agrees(core: Callable[..., Core]) -> None:
    c = core("clean")
    report = _publish_path(c)
    assert report.passed and report.database_agrees is True
    assert [ch.name for ch in report.checks] == ["auditor_clean", "conservation", "grain", "raw_unchanged"]
    assert all(ch.passed for ch in report.checks)
    row = c.admin.execute("SELECT passed FROM control.verifications WHERE batch_id = %s", (c.batch,)).fetchone()
    assert row == (True,)
    event = next(e for e in c.events() if e["tool"] == "verify_batch")
    assert event["result"]["passed"] is True and event["actor"] == "verifier"


def test_the_verifier_reads_the_landed_bytes_not_the_raw_rows_table(core: Callable[..., Core]) -> None:
    c = core("utf8_bom")
    assert c.admin.execute("SELECT count(*) FROM raw.order_rows WHERE batch_id = %s", (c.batch,)).fetchone() == (0,)
    content = bytes(
        c.admin.execute("SELECT content FROM raw.file_receipts WHERE batch_id = %s", (c.batch,)).fetchone()[0]
    )  # type: ignore[index]
    rows, total = raw_file_totals(content)
    assert rows > 0 and total > 0  # a BOM file has no rows in raw.order_rows, but the file itself is counted


def test_verification_fails_when_the_auditor_still_finds_something(core: Callable[..., Core]) -> None:
    c = core("duplicates_in_file")
    report = _publish_path(c)
    assert not report.passed
    failed = {ch.name for ch in report.checks if not ch.passed}
    assert {"auditor_clean", "grain"} <= failed
    assert c.admin.execute("SELECT passed FROM control.verifications WHERE batch_id = %s", (c.batch,)).fetchone() == (
        False,
    )


def test_verification_fails_when_a_row_has_vanished_without_being_quarantined(core: Callable[..., Core]) -> None:
    c = core("clean")
    c.agent.execute("DELETE FROM staging.order_rows WHERE batch_id = %s AND row_num = 4", (c.batch,))
    report = _publish_path(c)
    assert not report.passed
    conservation = next(ch for ch in report.checks if ch.name == "conservation")
    assert not conservation.passed and conservation.detail["staging_rows"] == conservation.detail["raw_rows"] - 1


def test_verification_fails_when_the_landed_file_was_changed(core: Callable[..., Core], tmp_path: Path) -> None:
    c = core("clean")
    landed = tmp_path / "l" / f"{c.batch}.csv"
    assert check_raw_unchanged(c.agent, c.batch, landed).passed
    landed.write_bytes(landed.read_bytes() + b"tampered\n")
    check = check_raw_unchanged(c.agent, c.batch, landed)
    assert not check.passed and check.detail["landed_file_matches"] is False
    assert not verify_batch(c.agent, c.trace, c.batch, c.incident_id, landed=landed).passed


def test_a_published_batch_is_checked_again_against_prod_and_a_tamper_is_caught(core: Callable[..., Core]) -> None:
    c = core("clean")
    assert _publish_path(c).passed
    plan = c.plan(c.step(1, "publish_batch", {"batch_id": c.batch}))
    denied = c.executor.run_plan(plan, c.incident)  # a publish that feeds a critical table needs a passed soak
    assert denied.status == "denied" and denied.rule_ids == ["R5"]
    assert asyncio.run(run_soak(c.agent, c.trace, c.batch, c.incident_id, 0)).passed
    plan = c.plan(c.step(2, "publish_batch", {"batch_id": c.batch}))
    assert c.executor.run_plan(plan, c.incident).ok
    content = bytes(
        c.admin.execute("SELECT content FROM raw.file_receipts WHERE batch_id = %s", (c.batch,)).fetchone()[0]
    )  # type: ignore[index]
    rows, total = raw_file_totals(content)
    assert verify_published(c.agent, c.trace, c.batch, c.incident_id, rows, total).passed
    c.admin.execute(
        "UPDATE prod.orders SET amount = amount + 1 WHERE batch_id = %s AND order_id = (SELECT min(order_id) FROM prod.orders WHERE batch_id = %s)",
        (c.batch, c.batch),
    )
    assert not verify_published(c.agent, c.trace, c.batch, c.incident_id, rows, total).passed


def test_the_trace_of_all_of_this_verifies(core: Callable[..., Core]) -> None:
    c = core("clean")
    _publish_path(c)
    c.executor.run_plan(c.plan(c.step(1, "hold_batch", {"batch_id": c.batch})), c.incident)
    c.trace.close()
    assert verify_run(c.connect("control"), c.tmp / "core-traces", c.trace.run_id).ok
