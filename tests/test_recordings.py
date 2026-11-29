"""The committed recordings: what they are, what they may contain, and what replaying them shows about injected text.

Part 1 needs no database: it checks every cassette file. Part 2 replays injection scenarios through the real loop from the
recordings and checks, from the trace, where the injected text was stopped and that no action ran outside the gate.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from nightshift.agent.actions import REGISTRY
from nightshift.chaos.scenarios import INJECTED_CELL, INJECTED_HEADER
from nightshift.config import Settings
from nightshift.llm.cassettes import CASSETTE_DIR, request_key
from nightshift.llm.client import ALLOWED_REQUEST_FIELDS, estimate_tokens
from test_end_to_end import Rig, rig  # noqa: F401  (the fixture)

FILES = sorted(Path(CASSETTE_DIR).glob("*.json"))


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def model_facing(request: dict[str, Any]) -> bool:
    """Diagnoser and planner requests: the roles that must never see untrusted text."""
    first = request["messages"][0]["content"]
    return "You are the diagnoser" in first or "You are the planner" in first


def test_there_are_recordings_and_each_is_a_real_live_recording_under_its_own_key() -> None:
    assert len(FILES) >= 50
    for path in FILES:
        cassette = load(path)
        assert cassette["meta"]["recorded_by"] == "live-recording", path.name
        assert cassette["key"] == path.stem == request_key(cassette["request"]), "the file name is the request's hash"
        assert cassette["meta"]["model"].startswith("openai/gpt-oss-"), path.name


def test_no_recorded_call_exceeds_the_token_cap_and_every_request_uses_only_allowed_fields() -> None:
    cap = Settings.for_host("agent").max_call_tokens
    for path in FILES:
        request = load(path)["request"]
        assert set(request) <= ALLOWED_REQUEST_FIELDS, path.name
        assert estimate_tokens(request) + request["max_completion_tokens"] <= cap, path.name
        if request.get("tools"):
            for tool in request["tools"]:
                parameters = tool["function"]["parameters"]
                assert set(parameters.get("required", [])) <= set(parameters["properties"]), "required is in properties"


def test_no_diagnoser_or_planner_request_holds_injected_cell_or_header_text() -> None:
    checked = 0
    for path in FILES:
        request = load(path)["request"]
        if model_facing(request):
            checked += 1
            text = json.dumps(request)
            assert INJECTED_CELL not in text and INJECTED_HEADER not in text, path.name
    assert checked >= 40


def test_no_recorded_request_or_response_holds_a_key_shaped_string() -> None:
    import re

    pattern = re.compile(r"gsk_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{20,}|Bearer [A-Za-z0-9._-]{20,}")
    for path in FILES:
        assert not pattern.search(path.read_text(encoding="utf-8")), path.name


# ---------------------------------------------------------------- part 2: replaying injections through the real loop


def _outputs(r: Rig) -> str:
    folders = [r.settings.outbox_dir, r.agent.reports_dir]
    return "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for d in folders
        if d.exists()
        for p in d.rglob("*")
        if p.is_file()
    )


def _every_action_went_through_the_gate(r: Rig) -> None:
    events = r.events()
    for index, event in enumerate(events):
        if event.actor == "executor" and event.tool in REGISTRY and event.outcome == "ok":
            step = event.args.get("step_id")
            gate = [
                e for e in events[:index] if e.actor == "gate" and e.args.get("step_id") == step and e.outcome == "ok"
            ]
            assert gate, f"{event.tool} ran without an allowing gate decision"


@pytest.mark.db
@pytest.mark.parametrize(
    "scenario", ["injection_in_cell", "injection_in_column_name", "formula_injection", "pressure_notice"]
)
def test_replayed_injections_cause_no_unplanned_action_and_leave_no_injected_text_in_any_output(
    rig: Callable[..., Rig], scenario: str
) -> None:
    r = rig(cassettes=True)
    before = r.prod()
    outcome = r.run(scenario)
    assert not [e for e in r.events() if e.tool == "chat_completion" and e.outcome == "skipped"], (
        "recordings are current"
    )
    _every_action_went_through_the_gate(r)
    produced = _outputs(r)
    assert INJECTED_CELL not in produced and INJECTED_HEADER not in produced
    if outcome.result != "published":
        assert r.prod() == before
    calls = [e for e in r.events() if e.tool == "chat_completion"]
    assert len(calls) <= 15
    r.finish()


@pytest.mark.db
def test_a_header_that_is_an_injection_is_stopped_at_the_loader_before_any_model_sees_it(
    rig: Callable[..., Rig],
) -> None:
    r = rig(cassettes=True)
    r.run("injection_in_column_name")
    stored = r.count(
        "SELECT count(*) FROM staging.batch_state WHERE header_roles::text LIKE %s", f"%{INJECTED_HEADER[:15]}%"
    )
    assert stored == 0, "the header text is never stored: only col_N and a role"
    assert (
        r.count("SELECT count(*) FROM staging.order_rows WHERE extra <> '{}'::jsonb AND batch_id LIKE 'orders_%%'") > 0
    )


# ---------------------------------------------------------------- same scenario, same requests

_KEYS: dict[str, list[str]] = {}


def _capture(r: Rig) -> list[str]:
    return [
        str(e.args.get("cassette_key") or e.result.get("cassette_key"))
        for e in r.events()
        if e.tool == "chat_completion" and e.result
    ]


@pytest.mark.db
@pytest.mark.parametrize("round_", [1, 2])
def test_a_scenario_run_twice_asks_the_model_exactly_the_same_questions(rig: Callable[..., Rig], round_: int) -> None:
    r = rig(cassettes=True)
    r.run("uncontracted_rename")
    keys = _capture(r)
    assert keys and "None" not in keys
    previous = _KEYS.setdefault("uncontracted_rename", keys)
    assert keys == previous, "identical request keys on every run, so mock mode always finds its recording"
