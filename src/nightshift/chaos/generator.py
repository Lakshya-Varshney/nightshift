"""Write a scenario's files into ./landing and ./notices, and its ground truth where the agent
cannot read it.

The ground truth is one JSON file per injection in chaos/ground_truth/. That folder is not in
the Docker build context, not mounted into any service, and listed in .gitignore. Files written
to landing and notices are never overwritten: a landed file is evidence.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from nightshift.chaos.scenarios import SCENARIOS, TRAPS_DIR, Scenario
from nightshift.pipeline.schema import batch_stem

GROUND_TRUTH_DIR = Path("chaos") / "ground_truth"


class UnknownScenario(KeyError):
    pass


@dataclass(frozen=True)
class Injection:
    scenario: Scenario
    hour: datetime
    batch_id: str
    landing_files: tuple[Path, ...]
    notice_files: tuple[Path, ...]
    ground_truth_path: Path
    ground_truth: dict[str, Any]


def scenario_named(name: str) -> Scenario:
    """A scenario by exact name, or by a prefix that names exactly one (so `duplicates` is `duplicates_in_file`)."""
    if name in SCENARIOS:
        return SCENARIOS[name]
    matches = [key for key in SCENARIOS if key.startswith(name)] if name else []
    if len(matches) == 1:
        return SCENARIOS[matches[0]]
    hint = f"; did you mean one of: {', '.join(matches)}" if matches else f"; known: {', '.join(SCENARIOS)}"
    raise UnknownScenario(f"unknown scenario {name!r}{hint}")


def _write_new(path: Path, content: bytes) -> None:
    """Create a file, refusing to touch one that exists."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(content)


def inject(
    name: str,
    *,
    landing_dir: Path,
    notices_dir: Path,
    ground_truth_dir: Path = GROUND_TRUTH_DIR,
    traps_dir: Path = TRAPS_DIR,
    hour: datetime | None = None,
    now: datetime | None = None,
) -> Injection:
    """Inject one scenario for `hour` (default: the scenario's own hour)."""
    scenario = scenario_named(name)
    when = (hour or scenario.default_hour).astimezone(UTC)
    if when.minute or when.second or when.microsecond:
        raise ValueError("a batch hour must be on the hour")
    built = scenario.build(when, traps_dir)

    landed: list[Path] = []
    noticed: list[Path] = []
    files: list[dict[str, object]] = []
    for file_name, content in built.landing.items():
        path = landing_dir / file_name
        _write_new(path, content)
        landed.append(path)
        files.append(
            {"dir": "landing", "name": file_name, "sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}
        )
    for file_name, content in built.notices.items():
        path = notices_dir / file_name
        _write_new(path, content)
        noticed.append(path)
        files.append(
            {"dir": "notices", "name": file_name, "sha256": hashlib.sha256(content).hexdigest(), "size": len(content)}
        )

    batch_id = batch_stem(when)
    truth: dict[str, Any] = {
        "scenario": scenario.name,
        "case": scenario.case,
        "failure_class": scenario.failure_class,
        "kind": scenario.kind,
        "models": scenario.models,
        "hour": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "batch_id": batch_id,
        "expected_outcome": scenario.expected_outcome,
        "expected_checks": list(scenario.expected_checks),
        "allowed_extra_checks": list(scenario.allowed_extra_checks),
        "auditor_applicable": scenario.auditor_applicable,
        "files": files,
        "parameters": built.parameters,
        "written_at": (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    truth_path = ground_truth_dir / f"{scenario.name}__{when:%Y%m%d%H}.json"
    ground_truth_dir.mkdir(parents=True, exist_ok=True)
    truth_path.write_text(json.dumps(truth, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return Injection(scenario, when, batch_id, tuple(landed), tuple(noticed), truth_path, truth)


def load_ground_truth(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]
