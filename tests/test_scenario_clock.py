"""The scenario table must not depend on what time it is when a judge runs it.

`missing_batch` asks the arrival check "is the next file overdue?" at a sandbox-calendar time (the batch hour plus 2h40). The check
also compares that with the file's receipt time. The runner used to stamp the receipt with the REAL clock, so the scenario passed
only while the real time was more than 75 minutes before the sandbox time: it started failing at about 11:25 UTC on 2026-11-30 and
would have failed for every judge after that (found while recording the demo video). These tests move the wall clock and assert the
result does not change.
"""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import UTC, datetime
from pathlib import Path

import pytest

from helpers import Connect
from nightshift.chaos import results
from nightshift.config import Settings

pytestmark = [pytest.mark.db]


class FakeDatetime(datetime):
    """datetime whose now() is far in the future, standing in for 'a judge runs this on another day'."""

    @classmethod
    def now(cls, tz=None):  # noqa: ANN001, ANN206
        return datetime(2031, 3, 9, 3, 0, tzinfo=tz or UTC)


@pytest.mark.parametrize("name", ["missing_batch", "clean"])
def test_a_scenario_gives_the_same_verdict_whatever_the_wall_clock_says(
    name: str, connect: Connect, tmp_path: Path, seeded: None, clean_batches: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from nightshift.agent import loop

    monkeypatch.setattr(loop, "datetime", FakeDatetime)  # the agent's default clock now reads 2031
    settings = dataclasses.replace(Settings.for_host("admin"), llm_mode="mock")
    row = asyncio.run(results.run_scenario(name, settings, connect("admin"), tmp_path))
    assert row.ok, (row.scenario, row.verdict)
