"""The morning report is built from the trace and the approvals table, and says what needs a human."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from helpers import Connect
from nightshift.report import morning_report
from test_end_to_end import Rig

pytestmark = [pytest.mark.db]

HOUR = datetime(2026, 11, 30, 10, tzinfo=UTC)


def test_the_report_counts_what_the_trace_holds_and_lists_what_needs_a_human(
    connect: Connect, tmp_path: Path, seeded: None, clean_batches: None
) -> None:
    rig = Rig(connect, tmp_path)
    row = rig.admin.execute("SELECT coalesce(max(ts), now()) FROM control.trace").fetchone()
    assert row is not None
    started = row[0]  # only what this test adds to the append-only trace
    clean = rig.run("clean", HOUR)
    held = rig.run("amount_times_100", HOUR + timedelta(hours=1))
    repaired = rig.run("duplicates_in_file", HOUR + timedelta(hours=2))
    assert (clean.result, held.result, repaired.result) == ("published", "escalated", "published")

    report = morning_report.collect(connect("control"), since=started)
    assert report.clean_batches == 1
    assert set(report.incidents) == {held.incident_id, repaired.incident_id}
    assert report.incidents[held.incident_id].outcome == "escalated"
    assert report.incidents[repaired.incident_id].outcome == "published"
    assert "dedupe_batch" in report.incidents[repaired.incident_id].steps
    text = morning_report.markdown(report)
    assert f"`{held.incident_id}`" in text.split("## What the agent did on its own")[0], (
        "the escalation is under 'needs a human'"
    )
    assert f"`{repaired.incident_id}`" in text.split("## What the agent did on its own")[1]
    assert (
        "1 batch(es) published with no incident, 2 incident(s) opened (1 repaired and published by the agent, 1 handed"
        in text
    )
    assert "(text omitted)" not in text


def test_an_empty_window_says_nothing_needs_a_human(connect: Connect) -> None:
    far_future = datetime.now(UTC) + timedelta(days=400)
    text = morning_report.markdown(morning_report.collect(connect("control"), hours=1, now=far_future))
    assert "0 incident(s) opened" in text and "Nothing." in text
