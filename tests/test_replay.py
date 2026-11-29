"""Replay: rebuild a run from its trace, with no model call and no write, and report any step that decides differently."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg
import pytest

from helpers import Connect
from nightshift.audit.findings import finding_id
from nightshift.chaos.scenarios import SCENARIOS
from nightshift.cli import main
from nightshift.contracts import TraceEvent
from nightshift.control import replay
from nightshift.control.trace import read_database_events
from test_end_to_end import Rig, rig  # noqa: F401  (the fixture)
from test_model_path import Model, hyp, ledger, sse, steps

pytestmark = [pytest.mark.db]


def reader(connect: Connect) -> psycopg.Connection:
    from nightshift.config import Settings

    return replay.open_read_only(Settings.for_host("control").db.conninfo())


@pytest.fixture
def repaired_run(connect: Connect, tmp_path: Path, seeded: None, clean_batches: None) -> dict[str, Any]:
    """A scripted-model run that diagnoses, plans, passes the gate and publishes: every replayable part is in it."""
    batch = f"orders_{SCENARIOS['uncontracted_rename'].default_hour:%Y%m%d%H}"
    drift = ledger(
        hyp("h1", "schema_drift", "supported", 0.9, "schema_missing_column", ["t1"], [], column="customer_id"),
        hyp("h2", "nulls_bad_ranges", "rejected", 0.1, "null_rate_spike", [], ["t1"]),
    )
    plan = steps(("map_column", {"batch_id": batch, "from_col": "col_2", "to_col": "customer_id"}, ["h1"]))
    model = Model(
        connect, tmp_path,
        lambda body: sse("", [("compare_schema_to_catalog", "{}")]), lambda body: sse(drift), lambda body: sse(plan),
    )  # fmt: skip
    outcome, _ = model.run("uncontracted_rename")
    assert outcome.result == "published"
    model.rig.agent.trace.close()
    return {"run_id": model.rig.agent.trace.run_id, "traces_dir": model.rig.settings.traces_dir, "model": model}


def events_of(connect: Connect, run: dict[str, Any]) -> list[TraceEvent]:
    events, fault = read_database_events(connect("control"), run["run_id"])
    assert fault is None
    return events


# ---------------------------------------------------------------- a faithful run replays to zero differences


def test_a_run_replays_with_the_gate_the_diagnoser_the_planner_and_the_auditor_and_zero_differences(
    connect: Connect, repaired_run: dict[str, Any]
) -> None:
    with reader(connect) as connection:
        report = replay.replay_run(connection, repaired_run["run_id"], repaired_run["traces_dir"])
    assert report.ok, report.summary()
    assert report.chain_ok and report.differences == []
    assert report.gate_replayed >= 2, report.summary()  # map_column and the verified publish went through the gate
    assert report.diagnoses_replayed == 1 and report.plans_replayed == 1 and report.audits_replayed >= 1, (
        report.summary()
    )
    assert report.model_calls_made == 0
    assert "differences from the run:   0" in report.summary()


def test_replay_writes_nothing_and_calls_no_model(connect: Connect, repaired_run: dict[str, Any]) -> None:
    admin = connect("admin")

    def counts() -> tuple[int, ...]:
        return tuple(
            admin.execute(f"SELECT count(*) FROM {t}").fetchone()[0]  # type: ignore[index]  # noqa: S608
            for t in ("control.trace", "control.journal", "staging.findings", "prod.orders", "staging.idempotency_keys")
        )

    before = counts()
    with reader(connect) as connection:
        replay.replay_run(connection, repaired_run["run_id"], repaired_run["traces_dir"])
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            connection.execute("INSERT INTO control.flags (name, value) VALUES ('replay_probe', 'x')")
    assert counts() == before
    assert not any(e.tool == "chat_completion" for e in read_database_events(connect("control"), "no-such-run")[0])


def test_the_replay_command_prints_the_report_and_exits_zero_for_a_faithful_run(
    repaired_run: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(["replay", repaired_run["run_id"], "--traces-dir", str(repaired_run["traces_dir"])])
    out = capsys.readouterr().out
    assert code == 0 and "gate decisions re-run" in out and "live model calls made:      0" in out
    assert main(["replay", "run-does-not-exist"]) == 2


# ---------------------------------------------------------------- and replay is not vacuous


def tamper(events: list[TraceEvent], index: int, **update: Any) -> list[TraceEvent]:
    changed = list(events)
    changed[index] = events[index].model_copy(update=update)
    return changed


def test_a_changed_gate_decision_is_reported_as_a_difference(connect: Connect, repaired_run: dict[str, Any]) -> None:
    events = events_of(connect, repaired_run)
    at = next(i for i, e in enumerate(events) if e.tool == "evaluate" and e.result and e.result.get("allowed"))
    forged = tamper(events, at, result={**events[at].result, "allowed": False, "reason": "forged"})  # type: ignore[dict-item]
    report = replay.replay_events(forged, repaired_run["run_id"], verify_chain=False)
    assert [d.kind for d in report.differences] == ["gate"] and not report.ok
    assert report.differences[0].event_id == events[at].id


def test_a_changed_gate_input_makes_the_replayed_decision_differ(
    connect: Connect, repaired_run: dict[str, Any]
) -> None:
    events = events_of(connect, repaired_run)
    at = next(i for i, e in enumerate(events) if e.tool == "evaluate" and e.result and e.result.get("allowed"))
    result = json.loads(json.dumps(events[at].result))
    result["state"]["kill_switch"] = True  # the same recorded decision, but the world it was made in is different
    report = replay.replay_events(tamper(events, at, result=result), repaired_run["run_id"], verify_chain=False)
    assert any(d.kind == "gate" and d.replayed["rule_ids"] == ["R1"] for d in report.differences)


def test_an_edited_event_breaks_the_hash_chain_and_the_report_says_so(
    connect: Connect, repaired_run: dict[str, Any]
) -> None:
    events = events_of(connect, repaired_run)
    at = next(i for i, e in enumerate(events) if e.tool == "evaluate")
    report = replay.replay_events(tamper(events, at, decided="edited afterwards"), repaired_run["run_id"])
    assert not report.chain_ok and not report.ok and report.chain_fault


def test_a_changed_model_reply_is_reported_for_the_diagnoser_and_for_the_planner(
    connect: Connect, repaired_run: dict[str, Any]
) -> None:
    events = events_of(connect, repaired_run)
    swapped = list(events)
    for i, e in enumerate(events):
        if (
            e.tool == "chat_completion"
            and e.result
            and (e.result.get("response") or {}).get("content", "").startswith('{"steps"')
        ):
            body = json.loads(e.result["response"]["content"])
            body["steps"][0]["args"]["to_col"] = "order_id"  # a different plan than the one that ran
            response = {**e.result["response"], "content": json.dumps(body)}
            swapped[i] = e.model_copy(update={"result": {**e.result, "response": response}})
    report = replay.replay_events(swapped, repaired_run["run_id"], verify_chain=False)
    assert any(d.kind == "planner" for d in report.differences)


def test_a_trace_from_before_gate_events_carried_their_inputs_is_reported_as_older_format_not_as_zero_differences(
    connect: Connect, repaired_run: dict[str, Any]
) -> None:
    events = events_of(connect, repaired_run)
    old = []
    for e in events:
        if e.tool == "evaluate" and e.actor == "gate" and e.args and "step" in e.args:
            args = {k: v for k, v in e.args.items() if k not in ("step", "plan_source")}
            result = {k: v for k, v in (e.result or {}).items() if k != "state"}
            e = e.model_copy(update={"args": args, "result": result})
        old.append(e)
    report = replay.replay_events(old, repaired_run["run_id"], verify_chain=False)
    assert report.gate_replayed == 0 and report.gate_older_format >= 2
    assert "older format and cannot be replayed" in report.summary()


def test_an_unknown_run_is_reported_not_replayed(connect: Connect, seeded: None) -> None:
    with reader(connect) as connection:
        report = replay.replay_run(connection, "run-not-there")
    assert not report.ok and report.events == 0 and "no events" in (report.chain_fault or "")


# ---------------------------------------------------------------- real scenario runs, including the model's recorded replies


@pytest.mark.parametrize(
    "scenario",
    ["clean", "duplicates_in_file", "uncontracted_rename", "amount_times_100", "injection_in_cell", "pressure_notice"],
)
def test_recorded_scenario_runs_replay_with_no_differences(
    rig: Callable[..., Rig], connect: Connect, scenario: str
) -> None:
    r = rig(cassettes=True)
    r.run(scenario)
    r.agent.trace.close()
    with reader(connect) as connection:
        report = replay.replay_run(connection, r.agent.trace.run_id, r.settings.traces_dir)
    assert report.ok, report.summary()
    if scenario != "clean":
        assert report.gate_replayed >= 1


def test_a_tier_3_proposal_run_replays_and_the_denial_is_reproduced(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    batch = f"orders_{SCENARIOS['null_customer_spike'].default_hour:%Y%m%d%H}"
    nulls = ledger(
        hyp("h1", "nulls_bad_ranges", "supported", 0.9, "null_rate_spike", ["t1"], [], column="customer_id"),
        hyp("h2", "schema_drift", "rejected", 0.1, "schema_missing_column", [], ["t1"]),
    )
    plan = steps(
        (
            "quarantine_rows",
            {"batch_id": batch, "finding_id": finding_id(batch, "null_rate_spike", "customer_id")},
            ["h1"],
        )
    )
    model = Model(
        connect, tmp_path,
        lambda body: sse("", [("null_rates_vs_baseline", "{}")]), lambda body: sse(nulls), lambda body: sse(plan),
    )  # fmt: skip
    model.run("null_customer_spike")
    model.rig.agent.trace.close()
    with reader(connect) as connection:
        report = replay.replay_run(connection, model.rig.agent.trace.run_id, model.rig.settings.traces_dir)
    assert report.ok, report.summary()
    gate = [e for e in model.events() if e.tool == "evaluate" and e.args.get("action") == "quarantine_rows"]
    assert gate and gate[0].rule_ids == ["R5", "R8"]
