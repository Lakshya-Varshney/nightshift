"""Failure behaviour of the agent loop: a file that cannot be read, a model call that is killed (judge finding M8)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from helpers import Connect
from nightshift.control.trace import read_file_events
from nightshift.llm.budget import Killed
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]


class KilledLlm:
    """A model client whose every call finds the kill latch set."""

    async def complete(self, *_a, **_k):  # noqa: ANN002, ANN003
        raise Killed("the kill latch is set")

    async def aclose(self) -> None:
        return None


def test_a_landed_file_that_vanishes_before_it_is_read_is_traced_and_skipped_not_fatal(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    outcome = rig.process(tmp_path / "landing" / "orders_2026113012.csv")  # never existed
    assert outcome.result == "skipped" and "could not be read" in outcome.note
    assert any(e.tool == "file_error" and e.outcome == "error" for e in rig.events())
    rig.finish()


def test_a_notice_that_vanishes_before_it_is_read_is_traced_and_skipped_not_fatal(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    asyncio.run(rig.agent.process_notice(tmp_path / "notices" / "gone.txt"))
    assert any(e.tool == "file_error" for e in rig.events())
    rig.finish()


def test_a_kill_during_the_diagnosis_stops_the_incident_and_writes_no_escalation(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    rig.agent.llm = KilledLlm()  # type: ignore[assignment]
    before = rig.prod()
    outcome = rig.run("column_swap")  # needs the model: no fast-path signature
    assert outcome.result == "stopped", outcome
    assert rig.prod() == before
    events = read_file_events(rig.agent.trace.path)[0]
    assert not any(e.tool == "escalate" for e in events), "a stopped run does not write an escalation draft"
    assert rig.outbox() == []
    rig.finish()


def test_a_kill_while_the_reader_runs_is_not_filed_as_a_claim_less_notice(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    rig.agent.llm = KilledLlm()  # type: ignore[assignment]
    done = rig.land("benign_notice")
    asyncio.run(rig.agent.process_notice(done.notice_files[0]))
    assert any(e.tool == "read_notice" and e.outcome == "stopped" for e in rig.events())
    rig.finish()
