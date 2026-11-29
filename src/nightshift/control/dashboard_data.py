"""What the dashboard shows, read from the database as the control role (CLAUDE.md section 12, "Live monitoring").

The brief asks for: current step, tool calls, decisions and cost so far. Everything here is a plain read of control.trace and
the staging tables; nothing in this module can change the agent or the data. Text that came from a source (a quote, a cell
value) is never put in a snapshot: the trace holds only ids, counts, enums and the model's own words, and the page renders
all of it with textContent, never as HTML.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from nightshift.agent.limits import Limits, load_usage
from nightshift.config import Settings
from nightshift.control import approvals, killswitch

PHASES = {
    "load_batch": "ingesting the file",
    "audit_batch": "auditing against baselines",
    "open_incident": "incident opened",
    "fast_path": "checking known signatures",
    "chat_completion": "waiting on the model",
    "diagnosis": "diagnosing",
    "llm_plan": "planning",
    "evaluate": "the gate is deciding",
    "verify_batch": "verifying",
    "soak": "soak: re-checking before publish",
    "publish_batch": "publishing",
    "escalate": "escalating to a human",
    "hold_batch": "holding the batch",
    "close_incident": "incident closed",
    "kill": "KILL pressed",
    "incident_stopped": "stopped by the kill switch",
}
RECENT_EVENTS = 60


def _short(value: Any, limit: int = 700) -> Any:
    if value is None:
        return None
    text = json.dumps(value, default=str)
    return value if len(text) <= limit else text[:limit] + "..."


def event_json(row: tuple[Any, ...]) -> dict[str, Any]:
    (
        event_id,
        run_id,
        incident_id,
        seq,
        ts,
        actor,
        saw,
        decided,
        tool,
        args,
        result,
        outcome,
        rule_ids,
        tokens,
        latency,
    ) = row
    return {
        "id": event_id, "run_id": run_id, "incident_id": incident_id, "seq": seq, "ts": ts.isoformat(),
        "actor": actor, "saw": saw, "decided": decided, "tool": tool, "outcome": outcome,
        "rule_ids": list(rule_ids or []), "tokens": tokens or {}, "latency_ms": latency,
        "args": _short(_without_request(args)), "result": _short(_without_response(result)),
    }  # fmt: skip


def _without_request(args: Any) -> Any:
    """A model call's full request is large and already in the trace: the stream shows its role, purpose and model."""
    if isinstance(args, dict) and "request" in args:
        return {k: v for k, v in args.items() if k != "request"}
    return args


UNTRUSTED_KEYS = frozenset({"response", "quotes", "bad_generation", "request"})
"""Result fields that hold text written by a notice or by the model. The trace keeps them (they are evidence); the dashboard
stream and the approval screen do not repeat them (D-029): a quote from a hostile notice has no business on a page."""


def scrub(value: Any, depth: int = 0) -> Any:
    """`value` without the untrusted fields, and with secrets and the planted canary masked, for display."""
    from nightshift.config import DEFAULT_CANARY
    from nightshift.intake.redact import redact_data

    if isinstance(value, dict) and depth < 4:
        value = {k: scrub(v, depth + 1) for k, v in value.items() if k not in UNTRUSTED_KEYS}
    elif isinstance(value, list) and depth < 4:
        value = [scrub(v, depth + 1) for v in value]
    return redact_data(value, canary=os.environ.get("NS_CANARY") or DEFAULT_CANARY)[0] if depth == 0 else value


def _without_response(result: Any) -> Any:
    return scrub(result)


EVENT_COLUMNS = (
    "id, run_id, incident_id, seq, ts, actor, saw, decided, tool, args, result, outcome, rule_ids, tokens, latency_ms"
)


def recent_events(connection: psycopg.Connection, limit: int = RECENT_EVENTS) -> list[dict[str, Any]]:
    rows = connection.execute(
        f"SELECT {EVENT_COLUMNS} FROM control.trace ORDER BY ts DESC, seq DESC LIMIT %s",
        (limit,),  # noqa: S608
    ).fetchall()
    return [event_json(r) for r in reversed(rows)]


def events_since(
    connection: psycopg.Connection, cursor: datetime, seen: set[str]
) -> tuple[list[dict[str, Any]], datetime]:
    """New events after `cursor`. A short overlap and a seen-set make the stream lose nothing when two writers' clocks
    or commits interleave; `seen` is pruned by the caller."""
    rows = connection.execute(
        f"SELECT {EVENT_COLUMNS} FROM control.trace WHERE ts > %s ORDER BY ts, seq",  # noqa: S608
        (cursor - timedelta(seconds=2),),
    ).fetchall()
    fresh = [r for r in rows if r[0] not in seen]
    for r in fresh:
        seen.add(r[0])
    newest = max((r[4] for r in rows), default=cursor)
    return [event_json(r) for r in fresh], max(newest, cursor)


def summarise_cost(rows: list[tuple[Any, ...]]) -> dict[str, Any]:
    """Cost from per-incident rows: (incident, calls, tokens in, tokens out, micro-dollars, calls replayed from a cassette)."""
    total_calls = sum(r[1] for r in rows)
    total_micro = sum(int(r[4]) for r in rows)
    mocked = sum(r[5] for r in rows)
    mock_mode = total_calls > 0 and mocked == total_calls
    return {
        "calls": total_calls, "tokens_in": sum(int(r[2]) for r in rows), "tokens_out": sum(int(r[3]) for r in rows),
        "usd": total_micro / 1_000_000, "mock": mock_mode, "replayed_calls": mocked, "live_calls": total_calls - mocked,
        "label": "$0, mock mode (recorded responses, nothing billed)" if mock_mode else f"${total_micro / 1_000_000:.4f} so far",
        "per_incident": [
            {"incident_id": r[0] or "(no incident)", "calls": r[1], "tokens_in": int(r[2]), "tokens_out": int(r[3]),
             "usd": int(r[4]) / 1_000_000}
            for r in rows[:8]
        ],
    }  # fmt: skip


def _cost_rows(connection: psycopg.Connection, run_id: str | None) -> list[tuple[Any, ...]]:
    return connection.execute(
        "SELECT incident_id, count(*), coalesce(sum((tokens ->> 'input')::bigint), 0),"
        " coalesce(sum((tokens ->> 'output')::bigint), 0), coalesce(sum((tokens ->> 'cost_micro_usd')::bigint), 0),"
        " count(*) FILTER (WHERE result ->> 'source' = 'cassette')"
        " FROM control.trace WHERE tool = 'chat_completion' AND outcome = 'ok' AND (%s::text IS NULL OR run_id = %s)"
        " GROUP BY incident_id ORDER BY 5 DESC",
        (run_id, run_id),
    ).fetchall()


def _cost(connection: psycopg.Connection) -> dict[str, Any]:
    """'Cost so far' is the latest agent run (the system as it is running now); the lifetime total sits beside it."""
    latest = connection.execute(
        "SELECT run_id FROM control.trace WHERE actor <> 'control' ORDER BY ts DESC, seq DESC LIMIT 1"
    ).fetchone()
    run = summarise_cost(_cost_rows(connection, latest[0] if latest else None))
    lifetime = summarise_cost(_cost_rows(connection, None))
    run["lifetime"] = {k: lifetime[k] for k in ("calls", "usd", "tokens_in", "tokens_out", "mock")}
    return run


def _current_incident(connection: psycopg.Connection) -> dict[str, Any] | None:
    """The newest incident. An incident id can repeat across runs (the same batch hour), so everything about it is looked
    up inside its own run and at or after the moment it opened."""
    row = connection.execute(
        "SELECT incident_id, ts, args, run_id FROM control.trace WHERE tool = 'open_incident'"
        " ORDER BY ts DESC, seq DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    incident_id, opened, args, run_id = row
    closed = connection.execute(
        "SELECT ts FROM control.trace WHERE run_id = %s AND incident_id = %s AND ts >= %s"
        " AND tool IN ('close_incident', 'incident_stopped') LIMIT 1",
        (run_id, incident_id, opened),
    ).fetchone()
    last = connection.execute(
        "SELECT tool, saw, decided, outcome FROM control.trace WHERE run_id = %s AND incident_id = %s AND ts >= %s"
        " ORDER BY ts DESC, seq DESC LIMIT 1",
        (run_id, incident_id, opened),
    ).fetchone()
    calls = connection.execute(
        "SELECT count(*) FROM control.trace WHERE run_id = %s AND incident_id = %s AND ts >= %s"
        " AND tool <> 'chat_completion'",
        (run_id, incident_id, opened),
    ).fetchone()
    return {
        "id": incident_id, "run_id": run_id, "batch": (args or {}).get("batch_id"), "open": closed is None,
        "opened_at": opened.isoformat(), "since": opened,
        "phase": _phase(last) if last and closed is None else "closed",
        "last_step": {"tool": last[0], "saw": last[1], "decided": last[2], "outcome": last[3]} if last else None,
        "tool_calls": int(calls[0]) if calls else 0,
    }  # fmt: skip


def _ledger(connection: psycopg.Connection, incident: dict[str, Any] | None) -> dict[str, Any]:
    empty: dict[str, Any] = {"hypotheses": [], "conflicts": [], "unknown": False}
    if incident is None:
        return empty
    row = connection.execute(
        "SELECT result FROM control.trace WHERE run_id = %s AND incident_id = %s AND ts >= %s"
        " AND tool = 'diagnosis' AND actor = 'diagnoser' ORDER BY ts DESC, seq DESC LIMIT 1",
        (incident["run_id"], incident["id"], incident["since"]),
    ).fetchone()
    if row is None or row[0] is None:
        return empty
    result = row[0]
    return {
        "hypotheses": [
            {"id": h["id"], "failure_class": h["failure_class"], "status": h["status"], "confidence": h["confidence"],
             "evidence_for": len(h.get("evidence_for", [])), "evidence_against": len(h.get("evidence_against", []))}
            for h in result.get("hypotheses", [])
        ],
        "conflicts": result.get("conflicts", []), "unknown": bool(result.get("unknown")),
        "demoted": result.get("demoted_for_lack_of_evidence", []),
    }  # fmt: skip


def _gate(connection: psycopg.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT ts, incident_id, args, result, outcome, rule_ids FROM control.trace WHERE tool = 'evaluate'"
        " AND actor = 'gate' ORDER BY ts DESC, seq DESC LIMIT 12"
    ).fetchall()
    return [
        {"ts": r[0].isoformat(), "incident_id": r[1], "action": (r[2] or {}).get("action"),
         "allowed": (r[3] or {}).get("allowed"), "tier": (r[3] or {}).get("tier"), "outcome": r[4],
         "rule_ids": list(r[5] or []), "reason": (r[3] or {}).get("reason", "")}
        for r in rows
    ]  # fmt: skip


def _agent(connection: psycopg.Connection, killed: bool) -> dict[str, Any]:
    sessions = connection.execute(
        "SELECT count(*) FROM pg_stat_activity WHERE usename = 'ns_agent' AND backend_type = 'client backend'"
    ).fetchone()
    latest = connection.execute(
        "SELECT run_id, ts, tool FROM control.trace WHERE actor <> 'control' ORDER BY ts DESC, seq DESC LIMIT 1"
    ).fetchone()
    age = (datetime.now(UTC) - latest[1]).total_seconds() if latest else None
    count = int(sessions[0]) if sessions else 0
    if killed:
        state = "KILLED"
    elif count == 0 and (age is None or age > 30):
        state = "OFFLINE"
    elif age is not None and age < 8:
        state = "WORKING"
    else:
        state = "IDLE"
    return {"state": state, "sessions": count, "last_event_age_s": round(age, 1) if age is not None else None,
            "run_id": latest[0] if latest else None}  # fmt: skip


def _budgets(connection: psycopg.Connection, settings: Settings, incident: dict[str, Any] | None) -> dict[str, Any]:
    limits = Limits.from_settings(settings)
    usage = load_usage(connection, incident["id"] if incident else None)
    calls = tokens = 0
    if incident:
        row = connection.execute(
            "SELECT count(*), coalesce(sum((tokens ->> 'input')::bigint + (tokens ->> 'output')::bigint), 0)"
            " FROM control.trace WHERE run_id = %s AND incident_id = %s AND ts >= %s"
            " AND tool = 'chat_completion' AND outcome = 'ok'",
            (incident["run_id"], incident["id"], incident["since"]),
        ).fetchone()
        calls, tokens = (int(row[0]), int(row[1])) if row else (0, 0)
    return {
        "steps": {"used": usage.incident_steps, "max": limits.steps},
        "model_calls": {"used": calls, "max": settings.budget_model_calls},
        "tokens": {"used": tokens, "max": settings.budget_tokens},
        "seconds": {"used": round(usage.incident_seconds), "max": limits.seconds},
        "repairs_today": {"used": usage.actions_today, "max": limits.actions_per_day},
        "breaker": {"failures": usage.consecutive_failures, "limit": limits.breaker_failures,
                    "open": usage.consecutive_failures >= limits.breaker_failures},
    }  # fmt: skip


def _phase(last: tuple[Any, ...]) -> str:
    tool, outcome = last[0], last[3]
    if tool == "fast_path" and outcome == "skipped":
        return "no known signature: waiting on the model to diagnose"
    return PHASES.get(tool, tool)


def _public(incident: dict[str, Any] | None) -> dict[str, Any] | None:
    """The incident as the page gets it (the raw timestamp used for scoping stays on the server)."""
    return None if incident is None else {k: v for k, v in incident.items() if k != "since"}


def _scoreboard(connection: psycopg.Connection) -> dict[str, int]:
    rows = connection.execute("SELECT coalesce(outcome, 'open'), count(*) FROM staging.incidents GROUP BY 1").fetchall()
    board = {str(k): int(v) for k, v in rows}
    board["incidents"] = sum(board.values())
    return board


def snapshot(connection: psycopg.Connection, settings: Settings) -> dict[str, Any]:
    approvals.ingest_proposals(connection)
    approvals.expire_stale(connection)
    signal = killswitch.latest_signal(connection)
    killed = signal is not None and signal.kind == "kill"
    incident = _current_incident(connection)
    agent = _agent(connection, killed)
    if agent["state"] == "IDLE" and agent["sessions"] and incident and incident["open"]:
        agent["state"] = (
            "WORKING"  # an open incident with the agent connected: it is waiting on something (a model call)
        )
    cost = _cost(connection)
    all_approvals = approvals.list_all(connection)
    pending = [approvals.describe(connection, a) for a in all_approvals if a.request.status in ("pending", "approved")]
    recent = [
        approvals.describe(connection, a) for a in all_approvals if a.request.status not in ("pending", "approved")
    ][:5]
    for item in recent:
        item["evidence"] = item["evidence"][:3]
    flags = dict(connection.execute("SELECT name, value FROM control.flags").fetchall())
    return {
        "now": datetime.now(UTC).isoformat(),
        "mode": "mock" if cost["mock"] else ("live" if cost["live_calls"] else "none"),  # of THIS run's model calls
        "agent": agent,
        "kill": {"killed": killed, "flag": flags.get("kill_switch", "off"),
                 "by": signal.issued_by if signal else None, "reason": signal.reason if signal else None},
        "incident": _public(incident), "ledger": _ledger(connection, incident),
        "gate": _gate(connection), "cost": cost, "budgets": _budgets(connection, settings, incident),
        "approvals": {"pending": pending, "recent": recent}, "scoreboard": _scoreboard(connection),
    }  # fmt: skip
