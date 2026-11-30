"""OpenLineage run events: built from a trace alone, deterministic, and checked against the required RunEvent fields."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from nightshift.control.trace import read_file_events
from nightshift.report import openlineage

EXAMPLES = Path("traces/examples")


def events_of(stem_suffix: str) -> list[dict]:
    (path,) = EXAMPLES.glob(f"run-*-{stem_suffix}.jsonl")
    events, fault = read_file_events(path)
    assert fault is None
    return openlineage.events_for_run(events)


def test_a_published_repair_is_a_complete_event_with_real_counts() -> None:
    (event,) = events_of("3df13c")  # the model-planned uncontracted rename, published
    assert event["eventType"] == "COMPLETE" and openlineage.validate(event) == []
    quality = event["inputs"][0]["inputFacets"]["dataQualityMetrics"]
    assert (quality["rowCount"], quality["bytes"], quality["columnMetrics"]) == (61, 4268, {})
    assert event["outputs"][0]["outputFacets"]["outputStatistics"]["rowCount"] == 61
    custom = event["run"]["facets"]["nightshift"]
    assert custom["outcome"] == "published" and custom["modelCalls"] == 6 and custom["gateDeniedRules"] == []
    assert custom["findings"] == ["schema_missing_column", "schema_unknown_column"]


def test_a_stopped_approval_path_is_a_fail_event_with_no_output() -> None:
    (event,) = events_of("f71762")  # a type change: tier 3, nothing published
    assert event["eventType"] == "FAIL" and event["outputs"] == []
    assert event["run"]["facets"]["nightshift"]["gateDeniedRules"] == ["R5", "R8"]


def test_a_killed_run_is_an_abort_event() -> None:
    events = events_of("fde10e")  # demo --kill
    assert [e["eventType"] for e in events] == ["ABORT"]


def test_the_same_trace_gives_the_same_events_and_the_run_id_is_a_uuid() -> None:
    first, second = events_of("3df13c"), events_of("3df13c")
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert str(uuid.UUID(first[0]["run"]["runId"])) == first[0]["run"]["runId"]


def test_every_committed_example_gives_valid_events() -> None:
    total = 0
    for path in sorted(EXAMPLES.glob("run-*.jsonl")):
        events, _ = read_file_events(path)
        for event in openlineage.events_for_run(events):
            total += 1
            assert openlineage.validate(event) == [], (path.name, event)
    assert total >= 5


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda e: e.pop("eventTime"), "missing eventTime"),
        (lambda e: e.pop("producer"), "missing producer"),
        (lambda e: e.pop("schemaURL"), "missing schemaURL"),
        (lambda e: e["job"].pop("name"), "missing job.name"),
        (lambda e: e["run"].update(runId="not-a-uuid"), "run.runId is not a UUID"),
        (lambda e: e.update(eventType="DONE"), "eventType"),
        (lambda e: e["inputs"][0].pop("namespace"), "a dataset in inputs has no namespace"),
    ],
)
def test_the_validator_catches_each_missing_required_field(mutate, expected: str) -> None:  # noqa: ANN001
    event = json.loads(json.dumps(events_of("3df13c")[0]))
    mutate(event)
    assert any(expected in problem for problem in openlineage.validate(event)), openlineage.validate(event)


def test_the_module_touches_no_database_and_no_network() -> None:
    source = Path(openlineage.__file__).read_text(encoding="utf-8")
    for banned in ("psycopg", "httpx", "requests", "urllib", "socket", "openai"):
        assert banned not in source, banned
