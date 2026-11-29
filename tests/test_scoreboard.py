"""The scoreboard's measurements: ground-truth row counts, the false-action rule, and timings read from a trace's timestamps."""

from __future__ import annotations

from pathlib import Path

import pytest

from nightshift.chaos import results, scoreboard

EXAMPLES = Path(__file__).resolve().parents[1] / "traces" / "examples"


@pytest.mark.parametrize(
    ("name", "rows"),
    [
        ("null_customer_spike", 17),
        ("unknown_customer", 10),
        ("injection_in_cell", 3),
        ("duplicates_in_file", 7),
        ("contracted_rename", 0),
        ("utf8_bom", 0),
    ],
)
def test_ground_truth_row_counts(name: str, rows: int) -> None:
    assert scoreboard.defect_rows(name) == rows


def _row(scenario: str, family: str, result: str, quarantined: int = 0, path: str = "no incident", prod: bool = False):
    return results.Row(
        scenario,
        "x",
        family,
        result,
        path,
        "",
        "ok",
        True,
        quarantined=quarantined,
        prod_changed=prod,  # type: ignore[arg-type]
    )


def test_a_repair_that_quarantines_rows_is_not_a_false_action_but_a_negative_control_that_does_is() -> None:
    dedupe = _row("duplicates_in_file", "publish", "published", quarantined=7, path="fast path")
    assert not scoreboard.is_false_action(dedupe), "a duplicate is a repair, not a scenario that needs no action"
    assert scoreboard.is_false_action(_row("weekend_dip", "publish", "escalated", path="diagnoser"))
    assert scoreboard.is_false_action(_row("clean", "publish", "published", quarantined=2))
    assert not scoreboard.is_false_action(_row("clean", "publish", "published"))


def test_changing_prod_in_a_scenario_that_must_be_held_is_a_false_action() -> None:
    assert scoreboard.is_false_action(_row("amount_times_100", "hold", "published", prod=True))
    assert not scoreboard.is_false_action(_row("amount_times_100", "hold", "escalated"))


def test_timings_come_from_the_trace_timestamps_and_are_ordered() -> None:
    examples = sorted(EXAMPLES.glob("run-*.jsonl"))
    repaired = next(p for p in examples if "publish_batch" in p.read_text(encoding="utf-8"))
    times = scoreboard.timings(repaired)
    assert times["detect_ms"] is not None and times["recover_ms"] is not None
    assert 0 <= times["detect_ms"] <= times["recover_ms"]


def test_every_scenario_has_a_defect_count_that_can_be_read() -> None:
    from nightshift.chaos.scenarios import SCENARIOS

    assert all(isinstance(scoreboard.defect_rows(name), int) for name in SCENARIOS)
