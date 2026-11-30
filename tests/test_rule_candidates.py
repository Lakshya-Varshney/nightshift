"""Rule promotion is a suggestion list: it reads traces, repeats nothing it cannot cite, and changes no rule."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from nightshift.agent import policy
from nightshift.report import rule_candidates


def _incident(
    run: str, number: int, *, steps: list[str], published: bool = True, undone: bool = False
) -> list[dict[str, Any]]:
    incident = f"inc_{number}"
    base = {"run_id": run, "incident_id": incident, "outcome": "ok"}
    events = [
        {**base, "actor": "diagnoser", "tool": "diagnosis", "result": {"hypotheses": [
            {"id": "h1", "status": "supported", "failure_class": "schema_drift", "params": {"check": "schema_missing_column"}},
            {"id": "h2", "status": "rejected", "failure_class": "nulls_bad_ranges", "params": {}},
        ]}},
        {**base, "actor": "agent", "tool": "llm_plan", "result": {"steps": steps, "cites": ["h1"]}},
    ]  # fmt: skip
    if published:
        events.append({**base, "actor": "agent", "tool": "publish_batch", "result": {}})
    if undone:
        events.append({**base, "actor": "executor", "tool": "undo_restore_from_quarantine", "result": {}})
    return events


def _write(path: Path, events: list[dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")


def test_a_repeated_verified_model_plan_is_listed_as_a_candidate(tmp_path: Path) -> None:
    for n in range(3):
        _write(tmp_path / f"run-{n}.jsonl", _incident(f"run-{n}", n, steps=["map_column", "publish_batch"]))
    candidates, looked, repaired = rule_candidates.collect(tmp_path, min_incidents=3)
    assert (looked, repaired) == (3, 3)
    (only,) = candidates
    assert only.steps == ("map_column", "publish_batch")
    assert only.diagnosis == ("schema_drift:schema_missing_column",), "only the supported hypothesis the plan cited"
    assert only.runs == 3 and len(only.incidents) == 3


def test_a_pair_below_the_threshold_or_not_verified_is_not_listed(tmp_path: Path) -> None:
    _write(tmp_path / "a.jsonl", _incident("a", 1, steps=["map_column"]) + _incident("a", 2, steps=["map_column"]))
    _write(tmp_path / "b.jsonl", _incident("b", 3, steps=["map_column"], published=False))
    _write(tmp_path / "c.jsonl", _incident("c", 4, steps=["map_column"], undone=True))
    candidates, looked, repaired = rule_candidates.collect(tmp_path, min_incidents=3)
    assert candidates == [] and looked == 4 and repaired == 2


def test_the_same_run_committed_twice_counts_once(tmp_path: Path) -> None:
    events = _incident("dup", 1, steps=["map_column"])
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    _write(tmp_path / "one" / "dup.jsonl", events)
    _write(tmp_path / "two" / "dup.jsonl", events)
    assert rule_candidates.collect(tmp_path, min_incidents=1)[1:] == (1, 1)


def test_it_enables_nothing_and_says_so(tmp_path: Path) -> None:
    before = frozenset(policy.FAST_PATH_RULES)
    for n in range(3):
        _write(tmp_path / f"r{n}.jsonl", _incident(f"r{n}", n, steps=["dedupe_batch", "publish_batch"]))
    candidates, looked, repaired = rule_candidates.collect(tmp_path, 3)
    text = rule_candidates.markdown(candidates, looked, repaired, 3)
    assert "Nothing in this list is enabled" in text and "a person writes it" in " ".join(text.split())
    assert frozenset(policy.FAST_PATH_RULES) == before, "FAST_PATH_RULES is never edited"
    source = Path(rule_candidates.__file__).read_text(encoding="utf-8")
    assert "psycopg" not in source and "llm" not in source.lower().replace("llm_plan", ""), "no database, no model"


def test_the_committed_traces_are_readable_and_a_small_sample_lists_nothing() -> None:
    candidates, looked, repaired = rule_candidates.collect(Path("traces"), 3)
    assert looked > 0 and repaired >= 1
    assert candidates == [] or all(len(c.incidents) >= 3 for c in candidates)
