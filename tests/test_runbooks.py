"""Runbooks and the pointer to them in an incident report: every claim names something that exists."""

from __future__ import annotations

import json
import re
from pathlib import Path

from nightshift.cli import build_parser
from nightshift.control.trace import read_file_events
from nightshift.report.incident_report import CHECK_RUNBOOK, build_report, validate_report

RUNBOOKS = Path("docs/runbooks")
EXAMPLES = Path("traces/examples")


def test_every_mapped_runbook_exists_and_every_runbook_is_used() -> None:
    names = set(CHECK_RUNBOOK.values())
    assert {p.stem for p in RUNBOOKS.glob("*.md")} - {"README"} == names
    index = (RUNBOOKS / "README.md").read_text(encoding="utf-8")
    assert all(f"({name}.md)" in index for name in names)


def test_every_auditor_check_seen_in_the_committed_traces_has_a_runbook() -> None:
    seen: set[str] = set()
    for path in EXAMPLES.glob("run-*.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event.get("tool") == "audit_batch":
                seen |= {f["check"] for f in (event.get("result") or {}).get("findings", [])}
    assert seen and seen <= set(CHECK_RUNBOOK), sorted(seen - set(CHECK_RUNBOOK))


def test_every_command_and_file_a_runbook_names_exists() -> None:
    commands = set(build_parser()._subparsers._group_actions[0].choices)  # type: ignore[union-attr,attr-defined]
    for page in RUNBOOKS.glob("*.md"):
        text = page.read_text(encoding="utf-8")
        for command in re.findall(r"python -m nightshift ([a-z][a-z-]*)", text):
            assert command in commands, (page.name, command)
        for ref in re.findall(r"`((?:SAFETY|README)\.md)`", text):
            assert Path(ref).is_file(), (page.name, ref)


def test_an_incident_report_points_to_the_runbook_and_stays_fully_cited() -> None:
    (path,) = EXAMPLES.glob("run-*-3df13c.jsonl")
    events, _ = read_file_events(path)
    report = build_report(events, "inc_orders_2026113012", "orders_2026113012")
    assert validate_report(report, events) == []
    text = report.render()
    assert "Runbook for this kind of failure: docs/runbooks/schema_drift.md. [evt run-" in text
    assert "## Where to read next" in text
