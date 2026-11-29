"""Crash resume (D-027): kill the agent process in the middle of a repair, start a new one, and it carries on without
repeating an action.

The kill is real: a child process runs the agent and calls `os._exit(137)` inside an action's transaction, so the
database session is cut mid-statement and nothing in Python gets to clean up. A second agent then finds the same file in
the landing folder and must finish the job."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest

from helpers import Connect
from nightshift.control.trace import read_file_events, verify_file
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]

CHILD = dedent(
    """
    import asyncio, dataclasses, os, sys
    from pathlib import Path
    import psycopg
    from nightshift.agent.actions import REGISTRY
    from nightshift.agent.loop import Agent
    from nightshift.cli import _configure_event_loop
    from nightshift.config import Settings

    _configure_event_loop()
    tmp, target, die_in = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    settings = dataclasses.replace(
        Settings.for_host("agent"), landing_dir=tmp / "landing", notices_dir=tmp / "notices",
        outbox_dir=tmp / "outbox", traces_dir=tmp / "traces", soak_seconds=0.0,
    )

    def die(ctx, args):
        os._exit(137)

    object.__setattr__(REGISTRY[die_in], "run", die)
    work = psycopg.connect(settings.db.conninfo(), autocommit=True)
    trace = psycopg.connect(settings.db.conninfo(), autocommit=True)
    agent = Agent(settings, work, trace)
    asyncio.run(agent.process_file(target))
    sys.exit(0)  # reaching here means the action never ran: the test must fail
    """
)


def crash(tmp_path: Path, target: Path, die_in: str) -> subprocess.CompletedProcess[str]:
    script = tmp_path / "crash_agent.py"
    script.write_text(CHILD, encoding="utf-8")
    return subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(script), str(tmp_path), str(target), die_in],
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip


def keys(rig: Rig) -> dict[str, str]:
    return {r[0]: r[1] for r in rig.admin.execute("SELECT action, outcome FROM staging.idempotency_keys").fetchall()}


def first_run_events(tmp_path: Path, rig: Rig) -> list[Any]:
    files = [p for p in (tmp_path / "traces").glob("run-*.jsonl") if p.stem != rig.agent.trace.run_id]
    assert len(files) == 1, files
    assert verify_file(files[0]).ok, "the killed run's trace is still a valid hash chain up to the kill"
    return read_file_events(files[0])[0]


CASES = [
    # (scenario, the action the process dies inside, actions finished before the kill, state the kill leaves the dying step
    #  in, the steps the resumed plan lists as already done: the publish plan holds only the publish)
    pytest.param(
        "utf8_bom",
        "rerun_ingest",
        ["normalize_file"],
        "started",
        ["normalize_file"],
        id="fast-path-repair-dies-in-its-second-step",
    ),
    pytest.param(
        "utf8_bom", "publish_batch", ["normalize_file", "rerun_ingest"], "started", [], id="dies-while-publishing"
    ),
    pytest.param(
        "uncontracted_rename", "map_column", [], "started", [], id="model-planned-repair-dies-in-its-only-step"
    ),
]


@pytest.mark.parametrize(("scenario", "die_in", "done_before", "state", "listed_as_done"), CASES)
def test_a_killed_agent_is_resumed_by_the_next_one_without_repeating_an_action(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None, scenario: str, die_in: str,
    done_before: list[str], state: str, listed_as_done: list[str],
) -> None:  # fmt: skip
    rig = Rig(connect, tmp_path, cassettes=(scenario == "uncontracted_rename"))
    landed = rig.land(scenario)
    target = landed.landing_files[0]
    before = rig.prod()

    child = crash(tmp_path, target, die_in)
    assert child.returncode == 137, (
        f"the child was not killed inside {die_in}: {child.returncode} {child.stderr[-400:]}"
    )

    # what the kill left behind: an open incident, the finished steps marked done, the killed step only 'started'
    assert rig.admin.execute("SELECT status FROM staging.incidents").fetchall() == [("open",)]
    after_kill = keys(rig)
    assert after_kill.get(die_in) == state
    assert all(after_kill.get(a) == "done" for a in done_before)
    assert rig.prod() == before, "the kill left prod untouched (a repair publishes only through the verified step)"
    killed_run = first_run_events(tmp_path, rig)
    assert not any(e.tool == die_in and e.outcome == "ok" for e in killed_run)

    outcome = rig.process(target)  # a new agent, the same file

    assert outcome.result == "published", outcome
    resumed = read_file_events(rig.agent.trace.path)[0]
    tools = [e.tool for e in resumed]
    assert "resume_incident" in tools
    resume_event = next(e for e in resumed if e.tool == "resume_incident")
    assert resume_event.args["previous_run"] and resume_event.result["had_a_plan"]
    skipped = [e.args["action"] for e in resumed if e.tool == "resume_skip"]
    assert sorted(skipped) == sorted(listed_as_done), "a finished step in the resumed plan is skipped, not run again"
    for action in done_before:
        assert not any(e.tool == action and e.outcome == "ok" for e in resumed), f"{action} ran again after the restart"
    ran_again = [e for e in resumed if e.tool == die_in and e.outcome == "ok"]
    assert len(ran_again) == 1, f"{die_in} should run exactly once, after the restart"
    assert rig.prod() != before, "the batch is published"
    assert rig.admin.execute(
        "SELECT count(*) FROM prod.batch_ledger WHERE batch_id = %s", (outcome.batch_id,)
    ).fetchone() == (1,)
    assert rig.admin.execute("SELECT status FROM staging.incidents").fetchall() == [("published",)]
    assert verify_file(rig.agent.trace.path).ok
    from nightshift.control.replay import replay_file

    replayed = replay_file(rig.agent.trace.path)
    assert replayed.chain_ok and replayed.differences == [], "a resumed run replays like any other"
    assert all(v == "done" for v in keys(rig).values())
    receipt = rig.admin.execute(
        "SELECT content, sha256 FROM raw.file_receipts WHERE batch_id = %s", (outcome.batch_id,)
    ).fetchone()
    assert receipt is not None and target.read_bytes() == bytes(receipt[0]), "the landed file was never touched"


def test_a_file_that_was_finished_is_not_resumed_or_repeated(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    landed = rig.land("utf8_bom")
    first = rig.process(landed.landing_files[0])
    assert first.result == "published"
    again = rig.process(landed.landing_files[0])
    assert again.result == "skipped", "an exact file that was already finished is skipped, as before"
    assert not any(e.tool == "resume_incident" for e in read_file_events(rig.agent.trace.path)[0])


def test_a_batch_that_was_loaded_but_never_audited_is_started_again(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    """The process died after ingest, before an incident existed: no plan, no incident row, nothing to resume from."""
    rig = Rig(connect, tmp_path)
    landed = rig.land("clean")
    target = landed.landing_files[0]
    child = crash(tmp_path, target, "publish_batch")
    assert child.returncode == 137, child.stderr[-400:]
    assert rig.admin.execute("SELECT count(*) FROM staging.incidents").fetchone() == (0,)
    outcome = rig.process(target)
    assert outcome.result == "published"
    events = read_file_events(rig.agent.trace.path)[0]
    assert any(e.tool == "resume_batch" for e in events)
    assert rig.admin.execute(
        "SELECT count(*) FROM prod.batch_ledger WHERE batch_id = %s", (outcome.batch_id,)
    ).fetchone() == (1,)
