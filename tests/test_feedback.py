"""A person's verdict on an incident is recorded by the control plane, shown to people, and changes nothing the agent does."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from helpers import Connect
from nightshift.control import feedback
from nightshift.report import morning_report, rule_candidates
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]


def test_a_verdict_is_traced_shown_in_the_morning_report_and_changes_no_flag(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    outcome = rig.run("uncontracted_rename")  # held and escalated
    rig.agent.close()
    control = connect("control")
    flags_before = control.execute("SELECT name, value FROM control.flags ORDER BY name").fetchall()
    done = feedback.record(
        control, tmp_path / "traces", incident_id=outcome.incident_id or "", verdict="false_alarm",
        by="on-call data engineer", note="upstream renamed it on purpose",
    )  # fmt: skip
    assert done["run_id"] == rig.agent.trace.run_id
    row = control.execute("SELECT actor, outcome, args FROM control.trace WHERE id = %s", (done["event"],)).fetchone()
    assert row is not None and row[0] == "control" and row[1] == "ok" and row[2]["verdict"] == "false_alarm"
    assert control.execute("SELECT name, value FROM control.flags ORDER BY name").fetchall() == flags_before
    morning = morning_report.markdown(morning_report.collect(control))
    assert "What people said about incidents" in morning and "false alarm, by on-call data engineer" in morning
    assert "change nothing the agent does" in morning
    assert [f["verdict"] for f in feedback.recent(control)][:1] == ["false_alarm"]


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({"verdict": "great"}, "verdict must be one of"),
        ({"by": " "}, "say who"),
        ({"note": "x" * 201}, "at most 200"),
        ({"incident_id": "inc_orders_2099010100"}, "no trace event names"),
    ],
)
def test_a_bad_verdict_is_refused_and_writes_nothing(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None, kwargs: dict[str, str], reason: str
) -> None:
    rig = Rig(connect, tmp_path)
    outcome = rig.run("uncontracted_rename")
    rig.agent.close()
    control = connect("control")
    count = lambda: control.execute("SELECT count(*) FROM control.trace WHERE tool = 'incident_feedback'").fetchone()  # noqa: E731
    before = count()
    args = {"incident_id": outcome.incident_id or "", "verdict": "confirmed", "by": "a person", "note": "", **kwargs}
    with pytest.raises(feedback.FeedbackRefused, match=reason):
        feedback.record(control, tmp_path / "traces", **args)
    assert count() == before


def _incident(run: str, number: int) -> list[dict]:
    base = {"run_id": run, "incident_id": f"inc_{number}", "outcome": "ok"}
    return [
        {**base, "actor": "diagnoser", "tool": "diagnosis", "result": {"hypotheses": [
            {"id": "h1", "status": "supported", "failure_class": "schema_drift", "params": {"check": "schema_missing_column"}}]}},
        {**base, "actor": "agent", "tool": "llm_plan", "result": {"steps": ["map_column"], "cites": ["h1"]}},
        {**base, "actor": "executor", "tool": "publish_batch", "result": {}},
    ]  # fmt: skip


def test_an_incident_a_person_called_a_false_alarm_is_left_out_of_the_rule_candidates(tmp_path: Path) -> None:
    for n in range(3):
        (tmp_path / f"run-{n}.jsonl").write_text(
            "\n".join(json.dumps(e) for e in _incident(f"run-{n}", n)) + "\n", encoding="utf-8"
        )
    assert len(rule_candidates.collect(tmp_path, 3)[0]) == 1
    verdict = {
        "run_id": "control-run", "incident_id": "inc_1", "outcome": "ok", "actor": "control", "tool": "incident_feedback",
        "args": {"run_id": "run-1", "incident_id": "inc_1", "verdict": "wrong_repair", "by": "x", "note": ""},
    }  # fmt: skip
    (tmp_path / "run-control.jsonl").write_text(json.dumps(verdict) + "\n", encoding="utf-8")
    candidates, looked, _ = rule_candidates.collect(tmp_path, 3)
    assert candidates == [] and looked == 3, "the verdict is not counted as an incident, and the flagged one is dropped"


def test_nothing_in_the_agent_reads_a_verdict() -> None:
    agent_code = "".join(p.read_text(encoding="utf-8") for p in Path("src/nightshift/agent").glob("*.py"))
    assert "incident_feedback" not in agent_code and "control.feedback" not in agent_code
