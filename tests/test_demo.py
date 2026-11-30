"""Demo mode: the real agent process, a schedule that delivers the broken batch, and an optional kill during the soak window."""

from __future__ import annotations

import pytest

from helpers import Connect
from nightshift.control.trace import read_file_events, verify_file
from nightshift.demo import run_demo
from test_dashboard import restore_agent

pytestmark = [pytest.mark.db, pytest.mark.timeout(240)]


def test_the_schedule_delivers_a_broken_batch_and_the_real_agent_repairs_it_alone(
    connect: Connect, seeded: None
) -> None:
    result = run_demo(delay=2.0, soak=1.0, announce=lambda _m: None)
    assert result.ok, result.problems
    assert result.outcome == "published" and result.batch == "orders_2026113012"
    assert result.unrecorded == 0 and result.model_calls > 0, "mock mode, every request had a recording"
    assert result.trace is not None and verify_file(result.trace).ok
    events = read_file_events(result.trace)[0]
    assert any(e.tool == "open_incident" for e in events) and any(e.tool == "publish_batch" for e in events)
    assert result.report and all("[evt " in line for line in result.report)
    assert "nobody typed anything" not in " ".join(result.lines), (
        "the schedule's message is the demo's, not the agent's"
    )


def test_the_kill_during_the_soak_window_stops_the_agent_and_is_traced(connect: Connect, seeded: None) -> None:
    try:
        said: list[str] = []
        result = run_demo(delay=1.0, soak=6.0, kill=True, announce=said.append, hold=1.0)
    finally:
        restore_agent(connect("admin"))
    assert result.ok, result.problems
    assert result.killed and result.trace is not None
    events = read_file_events(result.trace)[0]
    assert any(e.outcome == "stopped" for e in events), "a pending step was traced as stopped, never run"
    assert not any(e.tool == "publish_batch" and e.outcome == "ok" for e in events), "nothing was published"
    assert any(e.tool == "kill_ack" for e in events), "the agent acknowledged the kill before exiting"
    assert connect("agent").execute("SELECT 1").fetchone() == (1,), "unkill restored the agent login"
    assert any("stays in force for 1 s" in line for line in said), "the hold was announced"
