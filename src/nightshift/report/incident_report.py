"""The incident report: built only from trace events, and every sentence cites the events it came from.

build_report() takes trace events and nothing else. It never reads the database, a file, a notice or a
model reply, so nothing it says can be a claim that is not in the trace. Each sentence is a template
filled from structured event fields (ids, enums, numbers and the names of checks and actions); a string
that is not a plain identifier is left out and named "(text omitted)", so a source's wording cannot ride
out in a report. Free text in a trace (a `reason`) is never used.

Format of a citation: `[evt <event id>, <event id>]`. validate_report() checks that every sentence has one
and that each id is an event of the run.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from nightshift.contracts import TraceEvent

_PLAIN = re.compile(r"^[A-Za-z0-9_.:\-]{1,80}$")
CITATION = re.compile(r"\[evt ([^\]]+)\]")


@dataclass(frozen=True)
class Sentence:
    text: str
    cites: tuple[str, ...]

    def render(self) -> str:
        return f"{self.text} [evt {', '.join(self.cites)}]"


@dataclass
class Report:
    incident_id: str
    batch_id: str | None
    outcome: str
    sections: list[tuple[str, list[Sentence]]] = field(default_factory=list)

    def sentences(self) -> list[Sentence]:
        return [s for _, items in self.sections for s in items]

    def render(self) -> str:
        lines = [
            f"# Incident report: {self.incident_id}",
            "",
            "Built only from trace events. Every sentence ends with the events it came from.",
            "",
        ]
        for title, items in self.sections:
            if not items:
                continue
            lines += [f"## {title}", ""]
            lines += [f"- {sentence.render()}" for sentence in items]
            lines.append("")
        return "\n".join(lines)


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return value if _PLAIN.match(value) else "(text omitted)"
    if isinstance(value, list):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    return "(text omitted)"


def _facts(mapping: dict[str, Any] | None, skip: tuple[str, ...] = ()) -> str:
    if not mapping:
        return "nothing recorded"
    parts = [
        f"{key} {_value(value)}"
        for key, value in sorted(mapping.items())
        if key not in skip and not isinstance(value, dict)
    ]
    return ", ".join(parts) or "nothing recorded"


def _relevant(events: Sequence[TraceEvent], incident_id: str, batch_id: str | None) -> list[TraceEvent]:
    chosen = [
        e
        for e in events
        if e.incident_id == incident_id or (batch_id is not None and (e.args or {}).get("batch_id") == batch_id)
    ]
    return sorted(chosen, key=lambda e: e.seq)


CHECK_RUNBOOK = {
    **dict.fromkeys(
        (
            "schema_unknown_column", "schema_missing_column", "schema_contracted_rename", "type_cast_failure",
            "column_swap_suspected",
        ),
        "schema_drift",
    ),
    **dict.fromkeys(("duplicate_keys", "stale_reupload", "keys_already_published"), "duplicates"),
    **dict.fromkeys(
        (
            "null_rate_spike", "value_scale_shift", "sentinel_values", "distribution_shift",
            "unexpected_category_values", "formula_injection",
        ),
        "nulls_bad_ranges",
    ),
    **dict.fromkeys(
        (
            "file_truncated", "file_empty", "file_ragged_rows", "file_unbalanced_quote", "file_bad_delimiter",
            "file_utf8_bom", "file_unrecognized",
        ),
        "truncated_corrupt",
    ),
    **dict.fromkeys(("batch_overdue", "timestamps_outside_hour"), "late_missing"),
    "unknown_reference": "broken_references",
}  # fmt: skip
"""Which runbook (docs/runbooks/<name>.md) covers an auditor check."""


def build_report(events: Sequence[TraceEvent], incident_id: str, batch_id: str | None) -> Report:
    chosen = _relevant(events, incident_id, batch_id)
    if not chosen:
        raise ValueError("no trace events for this incident")
    arrival: list[Sentence] = []
    found: list[Sentence] = []
    decided: list[Sentence] = []
    done: list[Sentence] = []
    checked: list[Sentence] = []
    ending: list[Sentence] = []
    human: list[Sentence] = []
    further: list[Sentence] = []
    outcome = "unknown"

    for e in chosen:
        result, args = e.result or {}, e.args or {}
        step = args.get("step_id", "?")
        tool = e.tool or ""

        def line(bucket: list[Sentence], text: str, event: TraceEvent = e) -> None:
            bucket.append(Sentence(text, (event.id,)))

        if tool == "record_receipt":
            line(
                arrival,
                f"File for batch {_value(args.get('batch_id'))} landed ({_value(args.get('size_bytes'))} bytes, "
                f"sha256 {_value(str(args.get('sha256', ''))[:12])}); its exact bytes were kept as a receipt and the landed file was not touched.",
            )
        elif tool == "inspect_file":
            line(
                arrival,
                f"Structural checks found issues {_value(result.get('issues'))}; blocking ones: {_value(result.get('blocking'))}.",
            )
        elif tool == "hold_at_intake":
            line(arrival, "The file could not be loaded as it was, so nothing was loaded into staging.")
        elif tool == "load_batch":
            line(
                arrival, f"The file was loaded into raw and staging by header name ({_value(result.get('rows'))} rows)."
            )
        elif tool in ("audit_batch", "audit_arrival"):
            items = result.get("findings", [])
            if items:
                described = "; ".join(
                    f"{_value(f.get('check'))} on {_value(f.get('column') or 'the file')} "
                    f"({_value(f.get('severity'))}, {_value(f.get('row_count'))} rows, finding {_value(f.get('id'))})"
                    for f in items
                )
                line(found, f"The auditor ({tool}) raised {len(items)} finding(s): {described}.")
                books = list(dict.fromkeys(CHECK_RUNBOOK[f["check"]] for f in items if f.get("check") in CHECK_RUNBOOK))
                if books and not further:
                    names = ", ".join(f"docs/runbooks/{b}.md" for b in books)
                    line(further, f"Runbook for this kind of failure: {names}.")
            else:
                line(found, f"The auditor ({tool}) found nothing.")
        elif tool == "open_incident":
            line(
                found,
                f"Incident {incident_id} was opened for batch {_value(args.get('batch_id'))} "
                f"(trigger {_value(args.get('trigger'))}).",
            )
        elif tool == "correlate":
            line(
                found,
                f"The same check(s) {_value(result.get('shared_checks'))} also failed in incident(s) "
                f"{_value(result.get('correlated_incident_ids'))} within {_value(result.get('window_hours'))} hours, "
                "so this is probably one upstream problem seen more than once; each batch is still handled on its own.",
            )
        elif tool == "resume_incident":
            line(
                found,
                f"The agent process that opened this incident (run {_value(args.get('previous_run'))}) was interrupted; "
                f"a new process resumed it. Steps already done: {_value(result.get('steps_already_done'))}; steps cut off "
                f"and run again: {_value(result.get('steps_interrupted'))}.",
            )
        elif tool in ("fast_path", "default_response"):
            if result.get("matched"):
                line(
                    decided,
                    f"The fast path matched rule {_value(result.get('rule'))} and produced plan "
                    f"{_value(str(args.get('plan_hash', ''))[:12])} with steps {_value(result.get('steps'))}.",
                )
            elif tool == "default_response":
                line(
                    decided,
                    f"No known signature applies to this, so the default response was planned: hold the batch and escalate "
                    f"(plan {_value(str(args.get('plan_hash', ''))[:12])}, steps {_value(result.get('steps'))}). It repairs nothing.",
                )
            else:
                line(decided, "No fast-path signature matched.")
        elif tool == "evaluate" and e.actor == "gate":
            rules = ", ".join(e.rule_ids) or "none"
            verdict = (
                f"allowed at tier {_value(result.get('tier'))}" if result.get("allowed") else f"stopped by {rules}"
            )
            line(
                decided,
                f"The gate evaluated step {_value(step)} ({_value(args.get('action'))}): {verdict} (rules {rules}).",
            )
        elif tool == "would_run":
            line(
                decided,
                f"Shadow mode: step {_value(step)} ({_value(args.get('action'))}) was "
                f"{'allowed' if result.get('gate_allowed') else 'denied'} by the gate (tier {_value(result.get('tier'))}) "
                "but was not run; nothing was changed.",
            )
        elif tool == "shadow_stop":
            line(
                ending,
                "Shadow mode: the run stopped before verifying and publishing, so it changed nothing. "
                "A person decides whether to run the same batch with shadow mode off.",
            )
        elif tool == "register_undo":
            line(
                done,
                f"The undo ({_value(args.get('undo'))}) for step {_value(step)} was registered before the step ran.",
            )
        elif tool == "propose_approval":
            line(
                decided,
                f"Step {_value(step)} ({_value(args.get('action'))}) is tier 3, so it was proposed for approval "
                f"({_value(result.get('id'))}, expires {_value(result.get('expires_at'))}) and was not run.",
            )
            human.append(
                Sentence(
                    "A human must approve or deny that proposal in the control plane; nothing else can approve it.",
                    (e.id,),
                )
            )
        elif tool.startswith("undo_"):
            line(
                done,
                f"Rolled back step {_value(step)} with {_value(tool.removeprefix('undo_'))}: {_facts(result, ('error',))}"
                f"{' (the undo failed)' if e.outcome == 'error' else ''}.",
            )
        elif tool == "verify_batch":
            for check in result.get("checks", []):
                state = "passed" if check.get("passed") else "FAILED"
                line(
                    checked, f"Verifier check {_value(check.get('name'))} {state}: {_facts(check, ('name', 'passed'))}."
                )
            line(
                checked,
                f"The database {'agreed' if result.get('database_agrees') else 'did not agree'} when it recomputed the checks; "
                f"overall: {'safe to publish' if result.get('passed') else 'not safe to publish'}.",
            )
        elif tool == "verify_published":
            line(
                checked,
                f"After publishing, the published rows and amounts {'add up' if result.get('passed') else 'did NOT add up'} "
                f"against the raw file: {_facts(result, ('passed',))}.",
            )
        elif tool == "close_incident":
            outcome = str(result.get("outcome", "unknown"))
            line(
                ending,
                f"Outcome: {_value(outcome)}. Prod was {'changed by one verified publish' if outcome == 'published' else 'left as it was'}.",
            )
        elif e.actor == "executor" and e.outcome == "error":
            line(done, f"Step {_value(step)} ({_value(tool)}) failed with {_value(result.get('error'))}.")
        elif e.actor == "executor" and e.outcome == "ok":
            line(done, f"Step {_value(step)} ran {_value(tool)}: {_facts(result)}.")
            if tool == "escalate":
                human.append(
                    Sentence(
                        f"A human needs to read the escalation draft {_value(result.get('draft'))} and decide what happens next.",
                        (e.id,),
                    )
                )
            if tool == "request_redelivery":
                human.append(
                    Sentence(
                        f"A redelivery request draft ({_value(result.get('draft'))}) was written to the outbox; it was not sent.",
                        (e.id,),
                    )
                )

    return Report(
        incident_id,
        batch_id,
        outcome,
        [
            ("How it arrived", arrival),
            ("What the auditor found", found),
            ("What the agent decided", decided),
            ("What was done", done),
            ("What the verifier checked", checked),
            ("What happened to the batch", ending),
            ("What a human needs to do", human),
            ("Where to read next", further),
        ],
    )


def validate_report(report: Report, events: Sequence[TraceEvent]) -> list[str]:
    """Problems with a report: a sentence with no citation, or one citing an event that is not in the run."""
    known = {e.id for e in events}
    problems: list[str] = []
    for sentence in report.sentences():
        if not sentence.cites:
            problems.append(f"no citation: {sentence.text[:60]}")
        problems += [f"unknown event {cite}" for cite in sentence.cites if cite not in known]
    return problems
