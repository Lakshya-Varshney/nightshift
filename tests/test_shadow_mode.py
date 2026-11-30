"""Shadow mode: the agent investigates and plans, the gate judges every step, and nothing changes (D-032)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from helpers import Connect
from nightshift.agent.loop import Agent
from nightshift.config import Settings
from nightshift.control.replay import replay_file
from nightshift.control.trace import verify_file
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]


def shadow_rig(connect: Connect, tmp_path: Path, cassettes: bool = False) -> Rig:
    rig = Rig(connect, tmp_path, cassettes=cassettes)
    rig.agent.executor.shadow = True
    return rig


def state_of(rig: Rig) -> dict[str, int]:
    """Row counts of everything a repair would touch: prod, quarantine and the ledger of published batches."""
    return {
        t: rig.count(f"SELECT count(*) FROM {t}")
        for t in (
            "prod.orders",
            "prod.daily_revenue",
            "prod.customer_ltv",
            "prod.batch_ledger",
            "quarantine.order_rows",
        )
    }


def test_the_setting_is_off_by_default_and_rejects_unknown_values() -> None:
    assert Settings.for_host("agent").agent_mode == "act"
    assert Settings.from_env({"NS_DB_USER": "x", "NS_AGENT_MODE": "shadow"}).agent_mode == "shadow"
    with pytest.raises(ValueError, match="NS_AGENT_MODE"):
        Settings.from_env({"NS_DB_USER": "x", "NS_AGENT_MODE": "yolo"})


def test_the_agent_takes_shadow_mode_from_its_settings(connect: Connect, tmp_path: Path) -> None:
    settings = dataclasses.replace(
        Settings.for_host("agent"), agent_mode="shadow", traces_dir=tmp_path / "t", outbox_dir=tmp_path / "o"
    )
    agent = Agent(settings, connect("agent"), connect("agent"))
    assert agent.executor.shadow is True
    agent.close()


def test_a_fast_path_repair_in_shadow_mode_changes_nothing_and_says_what_it_would_do(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = shadow_rig(connect, tmp_path)
    before, prod_before = state_of(rig), rig.prod()
    outcome = rig.run("contracted_rename")  # a fast-path signature: act mode would map the column and publish
    assert outcome.result == "escalated" and "shadow mode" in outcome.note, outcome
    assert state_of(rig) == before and rig.prod() == prod_before, "prod, quarantine and the ledger are untouched"
    assert rig.outbox() == [], "no draft is written"
    events = rig.events()
    would = [e for e in events if e.tool == "would_run"]
    assert would and all(e.outcome == "skipped" and e.result["ran"] is False for e in would)
    assert any(e.tool == "shadow_stop" for e in events)
    ran = {"map_column", "publish_batch", "quarantine_rows", "hold_batch", "escalate", "notify_owner"}
    assert not any(e.actor == "executor" and e.tool in ran for e in events), "no action ran"
    assert not any(e.tool in ("register_undo", "propose_approval") for e in events), "nothing claimed, no approval"
    rig.finish()


def test_a_model_planned_incident_in_shadow_mode_plans_through_the_gate_and_changes_nothing(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = shadow_rig(connect, tmp_path, cassettes=True)  # the recorded Groq answers
    before, prod_before = state_of(rig), rig.prod()
    outcome = rig.run("uncontracted_rename")
    assert outcome.result == "escalated"
    assert state_of(rig) == before and rig.prod() == prod_before
    events = rig.events()
    assert any(e.tool == "llm_plan" for e in events), "the model still diagnosed and planned"
    assert any(e.tool == "evaluate" and e.actor == "gate" for e in events), "the gate still judged every step"
    assert any(e.tool == "would_run" for e in events)
    assert not any(e.tool == "publish_batch" for e in events)
    report = outcome.report.read_text(encoding="utf-8")
    assert "Shadow mode:" in report and "was not run" in report and "changed nothing" in report
    rig.finish()


def test_a_clean_batch_in_shadow_mode_is_not_published(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = shadow_rig(connect, tmp_path)
    before = state_of(rig)
    outcome = rig.run("clean")
    assert outcome.result == "skipped" and "shadow mode" in outcome.note
    assert state_of(rig) == before
    assert any(e.tool == "shadow_stop" for e in rig.events())
    rig.finish()


def test_a_shadow_trace_verifies_and_replays_with_no_difference(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = shadow_rig(connect, tmp_path, cassettes=True)
    rig.run("uncontracted_rename")
    path = rig.agent.trace.path
    rig.finish()
    assert verify_file(path).ok
    replayed = replay_file(path)
    assert replayed.chain_ok and not replayed.differences, replayed.differences


def test_a_shadow_run_is_an_other_event_in_lineage_never_a_complete_one(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    from nightshift.report import openlineage

    rig = shadow_rig(connect, tmp_path, cassettes=True)
    rig.run("uncontracted_rename")
    events = openlineage.events_for_run(rig.events())
    rig.finish()
    assert [e["eventType"] for e in events] == ["OTHER"]
    assert events[0]["outputs"] == [] and events[0]["run"]["facets"]["nightshift"]["outcome"] == "shadow"
