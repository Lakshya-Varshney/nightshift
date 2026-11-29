"""The correlator: incidents whose batches fail the same check within a day are linked, and the link reaches the report."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from helpers import Connect
from nightshift.control.trace import verify_file
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]

FIRST = datetime(2026, 11, 30, 10, tzinfo=UTC)
SECOND = datetime(2026, 11, 30, 11, tzinfo=UTC)


def test_two_batches_that_fail_the_same_check_are_linked(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    a = rig.run("amount_times_100", FIRST)
    b = rig.run("amount_times_100", SECOND)
    assert a.incident_id and b.incident_id and a.incident_id != b.incident_id
    links = [e for e in rig.events() if e.tool == "correlate"]
    assert len(links) == 1, "the first incident has nothing to correlate with; the second does"
    assert links[0].incident_id == b.incident_id
    assert links[0].result["correlated_incident_ids"] == [a.incident_id]
    assert "value_scale_shift" in links[0].result["shared_checks"]
    assert any(
        "also failed in incident" in line
        for line in (b.report.read_text(encoding="utf-8") if b.report else "").splitlines()
    ), "the incident report says so, citing the event"
    assert verify_file(rig.agent.trace.path).ok


def test_a_batch_that_fails_a_different_check_is_not_linked(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    rig.run("amount_times_100", FIRST)
    rig.run("truncated_file", SECOND)
    assert not [e for e in rig.events() if e.tool == "correlate"]


def test_a_clean_batch_correlates_with_nothing(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    rig.run("amount_times_100", FIRST)
    rig.run("clean", SECOND)
    assert not [e for e in rig.events() if e.tool == "correlate"]
