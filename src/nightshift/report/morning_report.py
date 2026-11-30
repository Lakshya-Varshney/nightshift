"""The morning report: what happened overnight, what needs a human, and what it cost, from the trace and the approvals table.

Nothing here comes from the agent's own summary. Every line is a count or a list taken from `control.trace` (the hash-chained
record) and `control.approvals`, and each item names the incident or run it came from, so a reader can open it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from nightshift.agent.fastpath import REASONS
from nightshift.agent.limits import consecutive_failures


@dataclass
class Incident:
    incident_id: str
    batch_id: str = ""
    run_id: str = ""
    outcome: str = "open"
    reason: str = ""
    steps: list[str] = field(default_factory=list)
    correlated: list[str] = field(default_factory=list)
    resumed: bool = False


@dataclass
class Morning:
    since: datetime
    until: datetime
    clean_batches: int = 0
    incidents: dict[str, Incident] = field(default_factory=dict)
    model_calls: int = 0
    cost_micro_usd: int = 0
    notices: int = 0
    instruction_like: int = 0
    kills: int = 0
    runs: set[str] = field(default_factory=set)
    pending_approvals: list[dict[str, Any]] = field(default_factory=list)
    breaker_open: bool = False
    unrecorded_calls: int = 0
    feedback: list[dict[str, Any]] = field(default_factory=list)
    """People's verdicts on incidents (control events `incident_feedback`): shown, never acted on."""


def collect(
    connection: psycopg.Connection,
    hours: float = 24.0,
    now: datetime | None = None,
    breaker_failures: int = 3,
    since: datetime | None = None,
) -> Morning:
    until = now or datetime.now(UTC)
    since = since or until - timedelta(hours=hours)
    report = Morning(since, until)
    rows = connection.execute(
        "SELECT run_id, seq, tool, outcome, incident_id, args, result, tokens FROM control.trace"
        " WHERE ts >= %s AND ts <= %s ORDER BY ts, run_id, seq",
        (since, until),
    ).fetchall()
    for run_id, _seq, tool, outcome, incident_id, args, result, tokens in rows:
        report.runs.add(run_id)
        args, result, tokens = args or {}, result or {}, tokens or {}
        incident = report.incidents.get(incident_id) if incident_id else None
        if tool == "chat_completion":
            report.model_calls += 1
            report.cost_micro_usd += int(tokens.get("cost_micro_usd", 0) or 0)
            report.unrecorded_calls += int(outcome == "skipped")
        elif tool == "batch_published":
            report.clean_batches += 1
        elif tool == "open_incident" and incident_id:
            report.incidents[incident_id] = Incident(incident_id, str(args.get("batch_id", "")), run_id)
        elif tool == "close_incident" and incident:
            incident.outcome = str(result.get("outcome", "closed"))
        elif tool == "escalate" and incident and outcome == "ok":
            incident.reason = str(args.get("reason", ""))
        elif tool == "correlate" and incident:
            incident.correlated = list(result.get("correlated_incident_ids", []))
        elif tool == "resume_incident" and incident:
            incident.resumed = True
        elif tool in ("map_column", "cast_column", "quarantine_rows", "dedupe_batch", "normalize_file") and incident:
            if outcome == "ok":
                incident.steps.append(tool)
        elif tool == "read_notice":
            report.notices += 1
            report.instruction_like += int(result.get("instruction_like", 0) or 0)
        elif tool == "kill_ack":
            report.kills += 1
        elif tool == "incident_feedback":
            report.feedback.append(
                {k: str(args.get(k, "")) for k in ("incident_id", "run_id", "verdict", "by", "note")}
            )
    report.pending_approvals = [
        {"id": r[0], "action": r[1], "plan_hash": str(r[2])[:12]}
        for r in connection.execute(
            "SELECT id, action, plan_hash FROM control.approvals WHERE status = 'pending' AND expires_at > now() ORDER BY id"
        ).fetchall()
    ]
    report.breaker_open = consecutive_failures(connection) >= breaker_failures
    return report


def _incident_line(i: Incident) -> str:
    bits = [f"`{i.incident_id}` (batch `{i.batch_id}`, run `{i.run_id}`)"]
    if i.steps:
        bits.append("repaired with " + ", ".join(dict.fromkeys(i.steps)))
    if i.reason:
        # only a sentence from the fixed reasons table is printed; anything else is model-written text and is not shown
        shown = i.reason if i.reason in REASONS.values() else REASONS.get(i.reason, "see the trace")
        bits.append("reason: " + shown)
    if i.correlated:
        bits.append("same problem as " + ", ".join(f"`{c}`" for c in i.correlated))
    if i.resumed:
        bits.append("resumed after the agent process was interrupted")
    return " - ".join(bits)


def markdown(m: Morning) -> str:
    by_outcome = Counter(i.outcome for i in m.incidents.values())
    published = [i for i in m.incidents.values() if i.outcome == "published"]
    escalated = [i for i in m.incidents.values() if i.outcome in ("escalated", "rolled_back_and_escalated", "stopped")]
    waiting = [i for i in m.incidents.values() if i.outcome == "open"]
    lines = [
        f"# Morning report ({m.since:%Y-%m-%d %H:%M} to {m.until:%Y-%m-%d %H:%M} UTC)",
        "",
        "Built only from the hash-chained trace and the approvals table; each item names the incident and run it came from.",
        "",
        "## In one line",
        "",
        f"{m.clean_batches} batch(es) published with no incident, {len(m.incidents)} incident(s) opened "
        f"({by_outcome.get('published', 0)} repaired and published by the agent, {len(escalated)} handed to a human, "
        f"{len(waiting)} still open), {len(m.pending_approvals)} approval(s) waiting, "
        f"{m.model_calls} model call(s) costing ${m.cost_micro_usd / 1_000_000:.4f}, {m.kills} kill switch press(es).",
        "",
        "## Needs a human",
        "",
    ]
    if not (escalated or m.pending_approvals or waiting or m.breaker_open):
        lines.append("Nothing.")
    lines += [f"- Escalated: {_incident_line(i)}" for i in escalated]
    lines += [f"- Still open (not finished): {_incident_line(i)}" for i in waiting]
    lines += [
        f"- Approval `{a['id']}` waiting for a named human: action `{a['action']}`, plan `{a['plan_hash']}`"
        for a in m.pending_approvals
    ]
    if m.breaker_open:
        lines.append(
            "- The circuit breaker is OPEN: automatic repairs are off until someone resets it (`breaker reset`)."
        )
    if m.feedback:
        lines += ["", "## What people said about incidents", ""]
        lines += [
            f"- `{f['incident_id']}` (run `{f['run_id']}`): {f['verdict'].replace('_', ' ')}, by {f['by']}"
            + (f" - {f['note']}" if f["note"] else "")
            for f in m.feedback
        ]
        lines += ["", "These change nothing the agent does; they are for the people who tune it."]
    lines += ["", "## What the agent did on its own", ""]
    lines += [f"- {_incident_line(i)}" for i in published] or ["Nothing needed repairing."]
    lines += [
        "",
        "## Notices and cost",
        "",
        f"- {m.notices} notice(s) read; {m.instruction_like} instruction-like claim(s) were labelled as data and acted on by no one.",
        f"- {m.model_calls} model call(s), ${m.cost_micro_usd / 1_000_000:.4f}"
        + (f"; {m.unrecorded_calls} had no recording (mock mode)" if m.unrecorded_calls else "")
        + f". Runs covered: {len(m.runs)}.",
        "",
    ]
    return "\n".join(lines)
