"""Replay a run from its trace (CLAUDE.md section 12: the audit-trail bonus, "reconstruct and replay what happened").

    python -m nightshift replay <run_id>

It rebuilds the run's decisions from what the trace recorded, with NO live model call and NO write of any kind (the
connection is opened read-only and the replay itself writes no trace), and reports every step whose rebuilt decision
differs from the original. What is re-run, and from what:

    trace         the hash chain of the run, and (if the file copy is present) that the database and file copies agree
    gate          every `evaluate` event is decided AGAIN by the real gate (agent.policy.evaluate) from the step and the
                  slice of the state recorded in that event. The decision must equal the recorded one: allowed, tier,
                  rule ids and reason
    diagnoser     the ledger is rebuilt by the real validation code from the model's RECORDED reply and the tool-result
                  events of that diagnosis, and must equal the recorded ledger (statuses, confidences, evidence ids,
                  demotions, conflicts)
    planner       the plan is rebuilt by the real plan validation from the RECORDED reply, and its hash must equal the
                  recorded plan hash
    auditor       only the FILE-level checks, which are a pure function of the receipt bytes, are re-run, and the recorded
                  finding ids are checked against their definition. The value checks read live staging and baselines that
                  later steps (and later batches) change, so they cannot be re-run faithfully from the trace; the report
                  says so instead of pretending

A trace written before the gate events carried their inputs is reported as "older format", never as zero differences.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
from pydantic import ValidationError

from nightshift.agent.diagnoser import ledger_summary
from nightshift.agent.ledger import build_diagnosis, parse_ledger, validate_competing
from nightshift.agent.planner import PlanOut, validate_plan
from nightshift.agent.policy import evaluate, state_from_slice
from nightshift.audit.checks import FILE_CHECKS, _file_findings
from nightshift.audit.findings import finding_id
from nightshift.contracts import PlanStep, TraceEvent
from nightshift.control.trace import (
    Fault,
    check_chain,
    compare_copies,
    find_trace_file,
    read_database_events,
    read_file_events,
)
from nightshift.intake import structure


@dataclass
class Difference:
    kind: str
    event_id: str
    what: str
    recorded: Any = None
    replayed: Any = None


@dataclass
class ReplayReport:
    run_id: str
    events: int = 0
    chain_ok: bool = True
    chain_fault: str | None = None
    gate_replayed: int = 0
    gate_older_format: int = 0
    diagnoses_replayed: int = 0
    plans_replayed: int = 0
    audits_replayed: int = 0
    audits_not_rerun: int = 0
    model_calls_made: int = 0
    differences: list[Difference] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.chain_ok and not self.differences

    @property
    def replayable(self) -> bool:
        return self.gate_replayed + self.diagnoses_replayed + self.plans_replayed + self.audits_replayed > 0

    def summary(self) -> str:
        lines = [
            f"replay of {self.run_id}: {self.events} events, trace chain {'intact' if self.chain_ok else 'BROKEN'}"
            + (f" ({self.chain_fault})" if self.chain_fault else ""),
            f"  gate decisions re-run:      {self.gate_replayed}"
            + (
                f"  ({self.gate_older_format} are in an older format and cannot be replayed)"
                if self.gate_older_format
                else ""
            ),
            f"  diagnoses rebuilt:          {self.diagnoses_replayed}",
            f"  plans rebuilt:              {self.plans_replayed}",
            f"  audits re-checked:          {self.audits_replayed} (file level; {self.audits_not_rerun} value check set(s) not re-run)",
            f"  live model calls made:      {self.model_calls_made}",
            f"  differences from the run:   {len(self.differences)}",
        ]
        lines += [f"  note: {n}" for n in self.notes]
        for d in self.differences:
            lines.append(
                f"  DIFFERENT [{d.kind}] {d.event_id}: {d.what}; recorded={d.recorded!r} replayed={d.replayed!r}"
            )
        if not self.replayable:
            lines.append("  nothing in this run could be replayed")
        return "\n".join(lines)


def _role(event: TraceEvent) -> str:
    """Which model role made a recorded call (the client records it in the event's arguments)."""
    return str((event.args or {}).get("role", ""))


def _reply(event: TraceEvent) -> str | None:
    response = ((event.result or {}).get("response") or {}) if event.result else {}
    return response.get("content") if isinstance(response, dict) else None


# ---------------------------------------------------------------- the gate


def _replay_gate(events: list[TraceEvent], report: ReplayReport) -> None:
    for event in events:
        if event.tool != "evaluate" or event.actor != "gate":
            continue
        args, result = event.args or {}, event.result or {}
        if "step" not in args or "state" not in result:
            if str(event.saw).startswith("step "):
                report.gate_older_format += 1
            continue
        try:
            step = PlanStep.model_validate(args["step"])
        except ValidationError:
            step = PlanStep.model_construct(**args["step"])  # a step the gate must still be able to refuse
        replayed = evaluate(step, state_from_slice(result["state"]))
        report.gate_replayed += 1
        recorded = {
            "allowed": result.get("allowed"), "tier": result.get("tier"), "rule_ids": list(event.rule_ids),
            "reason": result.get("reason"),
        }  # fmt: skip
        now = {
            "allowed": replayed.allowed,
            "tier": replayed.tier,
            "rule_ids": list(replayed.rule_ids),
            "reason": replayed.reason,
        }
        if recorded != now:
            report.differences.append(
                Difference("gate", event.id, f"the gate decided {step.action} differently", recorded, now)
            )


# ---------------------------------------------------------------- diagnoser and planner


def _replay_model_steps(events: list[TraceEvent], report: ReplayReport) -> None:
    by_incident: dict[str | None, list[TraceEvent]] = {}
    for event in events:
        by_incident.setdefault(event.incident_id, []).append(event)
    for incident_events in by_incident.values():
        diagnosis = None
        refs: dict[str, str] = {}
        last_diag_reply: str | None = None
        last_plan_reply: str | None = None
        for event in incident_events:
            if event.tool == "chat_completion" and event.outcome == "ok" and event.result is not None:
                role, reply = _role(event), _reply(event)
                if role == "diagnoser":
                    last_diag_reply = reply
                elif role == "planner":
                    last_plan_reply = reply
            elif event.actor == "diagnoser" and event.tool not in (None, "diagnosis") and (event.args or {}).get("ref"):
                refs[str(event.args["ref"])] = event.id
            elif event.tool == "diagnosis" and event.actor == "diagnoser" and event.result is not None:
                diagnosis = _rebuild_diagnosis(event, last_diag_reply, refs, report)
            elif event.tool == "llm_plan" and event.args is not None:
                _rebuild_plan(event, last_plan_reply, diagnosis, incident_events, report)


def _rebuild_diagnosis(event: TraceEvent, reply: str | None, refs: dict[str, str], report: ReplayReport) -> Any:
    if reply is None:
        report.notes.append(f"{event.id}: the diagnoser's reply was not recorded, so the ledger was not rebuilt")
        return None
    recorded = event.result or {}
    code_conflicts = [
        {"between": c["between"], "target": c.get("target")}
        for c in recorded.get("conflicts", [])
        if c.get("found_by") == "code"
    ]
    text = reply.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        out = parse_ledger(text)
        problem = validate_competing(out)
        if problem:
            raise ValueError(problem)
        rebuilt = build_diagnosis(out, dict(refs), code_conflicts)
    except (ValidationError, ValueError) as error:
        report.differences.append(
            Difference("diagnoser", event.id, "the recorded reply no longer validates", None, str(error)[:120])
        )
        return None
    report.diagnoses_replayed += 1
    now = json.loads(json.dumps(ledger_summary(rebuilt, out)))
    if now != json.loads(json.dumps(recorded)):
        report.differences.append(Difference("diagnoser", event.id, "the rebuilt ledger differs", recorded, now))
    return rebuilt


def _rebuild_plan(
    event: TraceEvent, reply: str | None, diagnosis: Any, incident_events: list[TraceEvent], report: ReplayReport
) -> None:
    if reply is None or diagnosis is None:
        report.notes.append(
            f"{event.id}: the planner's reply or the diagnosis was not available, so the plan was not rebuilt"
        )
        return
    args = event.args or {}
    incident_id = event.incident_id or ""
    batch = str(args.get("batch_id"))
    text = reply.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        plan = validate_plan(
            PlanOut.model_validate_json(text), incident_id=incident_id, batch_id=batch, diagnosis=diagnosis
        )
    except (ValidationError, ValueError) as error:
        report.differences.append(
            Difference("planner", event.id, "the recorded plan no longer validates", None, str(error)[:120])
        )
        return
    report.plans_replayed += 1
    if plan.hash != args.get("plan_hash"):
        report.differences.append(
            Difference("planner", event.id, "the rebuilt plan has a different hash", args.get("plan_hash"), plan.hash)
        )


# ---------------------------------------------------------------- the auditor (file level)

FILE_CHECK_NAMES = frozenset(FILE_CHECKS.values())


def _replay_audits(events: list[TraceEvent], connection: psycopg.Connection | None, report: ReplayReport) -> None:
    # batch -> how many derived copies (a BOM stripped, line endings fixed) had been made when an audit ran. The audit
    # looks at the newest derived copy once there is one, so the replay has to look at the same file.
    normalized: dict[str, int] = {}
    for event in events:
        if event.tool == "normalize_file" and event.actor == "executor" and event.outcome == "ok":
            made_for = str((event.args or {}).get("batch_id", ""))
            normalized[made_for] = normalized.get(made_for, 0) + 1
        if event.tool != "audit_batch" or event.actor != "auditor" or event.result is None:
            continue
        batch = str((event.args or {}).get("batch_id"))
        findings = event.result.get("findings", [])
        for f in findings:  # a finding's id is a pure function of what it is about
            if f.get("id") != finding_id(batch, f["check"], f.get("column")):
                report.differences.append(
                    Difference("auditor", event.id, "a finding id is not its definition", f.get("id"), None)
                )
        report.audits_not_rerun += 1
        if connection is None:
            continue
        made = normalized.get(batch, 0)
        if made:
            row = connection.execute(
                "SELECT content FROM staging.derived_files WHERE batch_id = %s ORDER BY id OFFSET %s LIMIT 1",
                (batch, made - 1),
            ).fetchone()
        else:
            row = connection.execute("SELECT content FROM raw.file_receipts WHERE batch_id = %s", (batch,)).fetchone()
        if row is None:
            report.notes.append(
                f"{event.id}: the file {batch} had at that point is gone, so its checks were not re-run"
            )
            continue
        drafts = _file_findings(batch, structure.inspect_bytes(bytes(row[0])), [])
        replayed = {d.check for d in drafts}
        recorded = {f["check"] for f in findings if f["check"] in FILE_CHECK_NAMES}
        report.audits_replayed += 1
        if not replayed <= recorded:  # the file shows a file-level problem the recorded audit did not report
            report.differences.append(
                Difference("auditor", event.id, "a file-level check was missed", sorted(recorded), sorted(replayed))
            )


# ---------------------------------------------------------------- entry points


def _check_own_hashes(events: list[TraceEvent]) -> Fault | None:
    """Re-validate every event, so its own hash is recomputed from its contents here and not trusted from when it was built."""
    for event in events:
        try:
            TraceEvent.model_validate(event.model_dump(mode="python"))
        except ValidationError:
            return Fault("the replayed events", event.seq, "this event's hash does not match its contents")
    return None


def replay_events(
    events: list[TraceEvent], run_id: str, connection: psycopg.Connection | None = None, *, verify_chain: bool = True
) -> ReplayReport:
    report = ReplayReport(run_id, events=len(events))
    if verify_chain:
        fault = _check_own_hashes(events) or check_chain(events, run_id, "the replayed events")
        report.chain_ok, report.chain_fault = fault is None, (str(fault) if fault else None)
    _replay_gate(events, report)
    _replay_model_steps(events, report)
    _replay_audits(events, connection, report)
    return report


def replay_run(connection: psycopg.Connection, run_id: str, traces_dir: Path | None = None) -> ReplayReport:
    """Replay a run from the database copy of its trace, comparing it with the file copy when that is present."""
    events, fault = read_database_events(connection, run_id)
    if not events:
        report = ReplayReport(run_id)
        report.chain_ok, report.chain_fault = False, "no events for this run in the database"
        return report
    report = replay_events(events, run_id, connection)
    if fault is not None:
        report.chain_ok, report.chain_fault = False, str(fault)
    if traces_dir is not None:
        path = find_trace_file(traces_dir, run_id)
        if path is not None:
            file_events, file_fault = read_file_events(path)
            mismatch = file_fault or compare_copies(events, file_events)
            if mismatch is not None:
                report.chain_ok, report.chain_fault = False, f"the database and file copies disagree: {mismatch}"
        else:
            report.notes.append("the file copy of the trace is not available here; only the database copy was replayed")
    return report


def replay_file(path: Path, connection: psycopg.Connection | None = None) -> ReplayReport:
    """Replay a run from its file copy alone (no database): a committed example, or a fresh clone with an empty database.

    The gate, the diagnoser's ledger and the planner's plan are rebuilt exactly as in replay_run. The auditor's file-level
    checks need the landed file's receipt, which only the database holds, so they are not re-run and the report says so."""
    events, fault = read_file_events(path)
    run_id = path.stem
    if not events:
        report = ReplayReport(run_id)
        report.chain_ok, report.chain_fault = False, str(fault) if fault else "the file holds no events"
        return report
    report = replay_events(events, run_id, connection)
    if fault is not None:
        report.chain_ok, report.chain_fault = False, str(fault)
    if connection is None:
        report.notes.append(
            "file only: the auditor's file-level checks need the database's receipts and were not re-run"
        )
    return report


def open_read_only(conninfo: str) -> psycopg.Connection:
    """A connection that cannot write: replay changes nothing."""
    return psycopg.connect(conninfo, connect_timeout=5, autocommit=True, options="-c default_transaction_read_only=on")
