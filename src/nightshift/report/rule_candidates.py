"""Rule promotion, as a suggestion list and nothing more.

A fast-path rule is code that lets the agent repair a known failure without the model. When the model keeps proposing the
same plan for the same diagnosis and the repair keeps verifying, that pair is a candidate for a rule. This module finds
candidates by reading committed or local trace files. It writes one Markdown report and changes nothing:

* it never edits `FAST_PATH_RULES`, `fastpath.py`, the catalog, a threshold or any `meta` row;
* it opens no database connection and calls no model;
* a rule exists only when a person writes it in code, with tests, and it then passes the same gate as everything else.

Promotion is "a human reads this list", and the report says so at the top.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_MIN_INCIDENTS = 3


@dataclass(frozen=True)
class Candidate:
    diagnosis: tuple[str, ...]
    """Sorted `failure_class:check` strings of the supported hypotheses the plan cited."""
    steps: tuple[str, ...]
    """The plan's actions, in order."""
    incidents: tuple[str, ...]
    """`run_id/incident_id` of every incident that matched."""
    runs: int = 0


def _events(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return events


def _supported(event: dict[str, Any], cited: list[str]) -> list[str]:
    found: list[str] = []
    for hypothesis in (event.get("result") or {}).get("hypotheses", []):
        if hypothesis.get("status") == "supported" and hypothesis.get("id") in cited:
            params = hypothesis.get("params") or {}
            check = params.get("check") if isinstance(params.get("check"), str) else "-"
            found.append(f"{hypothesis.get('failure_class')}:{check}")
    return sorted(set(found))


def _incident_signature(events: list[dict[str, Any]]) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """The (diagnosis, steps) of one incident, or None unless a model plan was published and verified without an undo."""
    tools = [str(e.get("tool")) for e in events]
    plans = [e for e in events if e.get("tool") == "llm_plan"]
    diagnoses = [e for e in events if e.get("tool") == "diagnosis" and e.get("actor") == "diagnoser"]
    published = [
        e for e in events if e.get("tool") in ("publish_batch", "batch_published") and e.get("outcome") == "ok"
    ]
    if not plans or not diagnoses or not published or any(t.startswith("undo_") for t in tools):
        return None
    result = plans[-1].get("result") or {}
    steps = tuple(str(s) for s in result.get("steps", []))
    cited = [str(c) for c in result.get("cites", [])]
    diagnosis = tuple(_supported(diagnoses[-1], cited))
    if not steps or not diagnosis:
        return None
    return diagnosis, steps


def collect(directory: Path, min_incidents: int = DEFAULT_MIN_INCIDENTS) -> tuple[list[Candidate], int, int]:
    """(candidates, incidents looked at, incidents with a verified model repair), from every `*.jsonl` under `directory`."""
    seen: set[str] = set()
    flagged: set[str] = set()  # incidents a person called a false alarm or a wrong repair
    groups: dict[tuple[tuple[str, ...], tuple[str, ...]], list[str]] = defaultdict(list)
    looked, repaired = 0, 0
    for path in sorted(directory.rglob("*.jsonl")):
        by_incident: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for event in _events(path):
            if event.get("tool") == "incident_feedback":  # a person's verdict, written by the control plane
                said = event.get("args") or {}
                if said.get("verdict") in ("false_alarm", "wrong_repair"):
                    flagged.add(f"{said.get('run_id')}/{said.get('incident_id')}")
                continue
            if event.get("incident_id"):
                by_incident[f"{event.get('run_id')}/{event['incident_id']}"].append(event)
        for key, events in by_incident.items():
            if key in seen:  # the same run can be committed twice (traces/ and traces/examples/)
                continue
            seen.add(key)
            looked += 1
            signature = _incident_signature(events)
            if signature is not None:
                repaired += 1
                groups[signature].append(key)
    kept = {sig: [k for k in keys if k not in flagged] for sig, keys in groups.items()}  # people's flags win
    candidates = [
        Candidate(diagnosis=diagnosis, steps=steps, incidents=tuple(keys), runs=len({k.split("/")[0] for k in keys}))
        for (diagnosis, steps), keys in sorted(kept.items(), key=lambda item: -len(item[1]))
        if len(keys) >= min_incidents
    ]
    return candidates, looked, repaired


def markdown(candidates: list[Candidate], looked: int, repaired: int, min_incidents: int) -> str:
    lines = [
        "# Fast-path rule candidates (suggestions only)",
        "",
        "Nothing in this list is enabled. NightShift never turns a candidate into a rule by itself: a rule exists only when a",
        "person writes it in `src/nightshift/agent/fastpath.py` and `FAST_PATH_RULES` with tests, and it then passes the same",
        "policy gate as every other step.",
        "",
        f"Looked at {looked} incidents; {repaired} were repaired by a model plan that verified and published with no undo.",
        f"A pair is listed when the same diagnosis and the same plan repeat in at least {min_incidents} incidents.",
        "Repeats that come from replaying one recorded scenario (mock mode, `judge`, `demo`) are the same incident again, not",
        "independent evidence: count only incidents from real, different batches before acting on a candidate.",
        "",
    ]
    if not candidates:
        lines.append("No pair repeated often enough. That is the expected result on a small sample.")
    for number, candidate in enumerate(candidates, start=1):
        lines += [
            f"## Candidate {number}: {', '.join(candidate.diagnosis)}",
            "",
            f"- The model planned `{' -> '.join(candidate.steps)}` in {len(candidate.incidents)} incidents across"
            f" {candidate.runs} runs, and every one verified and published.",
            f"- Incidents: {', '.join(candidate.incidents)}",
            "- Before this becomes a rule, a person should check that deterministic checks alone determine the diagnosis,"
            " and that the repair needs no judgement about what the upstream team meant.",
            "",
        ]
    return "\n".join(lines) + "\n"
