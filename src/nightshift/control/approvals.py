"""Tier 3 approvals (CLAUDE.md sections 8, 9 and 11): a human decides, and ONLY the control plane runs the action.

The path of one approval, and what each step guarantees:

    proposal   the agent can only INSERT into the trace, so a tier 3 step is a `propose_approval` trace event that carries
               the FULL plan. `ingest_proposals` copies it into control.approvals, and only after the run's hash chain
               verifies. The request binds the evidence (event ids of the gate decision, the diagnosis and the tool results
               it rests on), the exact action and arguments through the plan hash, and an expiry.
    decision   `approve` / `deny` record WHO decided (`by` is required) and when. Both refuse an expired request:
               an approval that was not used before `expires_at` is expired, which means denied.
    dispatch   `run_approved` re-derives the plan hash from the stored plan, and checks the plan against the proposal event
               in the trace. Any change to the plan, the action or its arguments invalidates the approval. Then it CONSUMES
               the approval atomically, on the database clock, before anything runs:

                   UPDATE control.approvals SET status = 'consumed' ... WHERE id = %s AND status = 'approved'
                          AND expires_at > now() RETURNING ...

               so an expired approval never runs and a second dispatch finds nothing to consume. Then: a snapshot of the
               rows the action may change, the action itself inside one transaction, and a post-action verification, each a
               trace event; the verification's event id is stored on the approval.

What it does NOT do: publish. After an approved action the batch stays held. Publishing is a separate step that needs a
fresh verification, so an approval can never be a back door around the verifier and the soak.

Time: expiry is decided by the database clock, never the agent's or the caller's.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from pydantic import ValidationError

from nightshift.agent.actions import REGISTRY, ActionContext, ActionError
from nightshift.agent.verifier import check_conservation, check_raw_unchanged, raw_file_totals
from nightshift.config import Settings
from nightshift.contracts import ApprovalRequest, Plan
from nightshift.control.trace import TraceWriter, check_chain, read_database_events

COLUMNS = (
    "id, plan_hash, step_id, action, args, evidence_event_ids, requested_at, expires_at, status, decided_by, "
    "post_check_event_id, incident_id, batch_id, plan_source, plan, proposal_event_id, decided_at, consumed_at, note"
)
RUNNABLE_BY_CONTROL = frozenset(
    {"quarantine_rows", "dedupe_batch", "cast_column", "map_column", "purge_quarantine", "delete_prod_rows"}
)
"""alter_prod_schema is a human migration: no approval runs it, and the request says so."""


class ApprovalRefused(RuntimeError):
    """The approval may not run (or be decided). `code` is stable, for tests and the dashboard."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class ApprovalRow:
    request: ApprovalRequest
    incident_id: str | None
    batch_id: str | None
    plan_source: str | None
    plan: dict[str, Any]
    proposal_event_id: str | None
    decided_at: datetime | None
    consumed_at: datetime | None
    note: str


@dataclass
class RunReport:
    approval_id: str
    action: str
    result: dict[str, Any] = field(default_factory=dict)
    snapshot_rows: int = 0
    post_check_event_id: str | None = None
    post_check_ok: bool = False
    events: list[str] = field(default_factory=list)


def _row(values: tuple[Any, ...]) -> ApprovalRow:
    (aid, phash, step, action, args, evidence, requested, expires, status, decided_by, post_check,
     incident, batch, source, plan, proposal, decided_at, consumed_at, note) = values  # fmt: skip
    request = ApprovalRequest(
        id=aid, plan_hash=phash, step_id=step, action=action, args=dict(args), evidence_event_ids=list(evidence),
        requested_at=requested, expires_at=expires, status=status, decided_by=decided_by, post_check_event_id=post_check,
    )  # fmt: skip
    return ApprovalRow(request, incident, batch, source, dict(plan), proposal, decided_at, consumed_at, note)


def get(connection: psycopg.Connection, approval_id: str) -> ApprovalRow | None:
    values = connection.execute(f"SELECT {COLUMNS} FROM control.approvals WHERE id = %s", (approval_id,)).fetchone()  # noqa: S608
    return _row(values) if values else None


def list_all(connection: psycopg.Connection) -> list[ApprovalRow]:
    expire_stale(connection)
    rows = connection.execute(f"SELECT {COLUMNS} FROM control.approvals ORDER BY requested_at DESC, id").fetchall()  # noqa: S608
    return [_row(v) for v in rows]


def expire_stale(connection: psycopg.Connection) -> int:
    """Past `expires_at` a pending or approved request is expired: denied, never run. Decided on the database clock."""
    done = connection.execute(
        "UPDATE control.approvals SET status = 'expired', note = 'expired before it was used'"
        " WHERE status IN ('pending', 'approved') AND expires_at <= now()"
    )
    return done.rowcount


# ---------------------------------------------------------------- proposals


def ingest_proposals(connection: psycopg.Connection) -> list[str]:
    """Copy new `propose_approval` trace events into control.approvals. Returns the ids that were added.

    The run's hash chain is verified first: a proposal from a run whose history does not verify is not trusted."""
    runs = connection.execute(
        "SELECT DISTINCT run_id FROM control.trace t WHERE tool = 'propose_approval'"
        " AND (t.result ->> 'expires_at')::timestamptz > now()"  # a request past its expiry can never be decided: skip it
        " AND EXISTS (SELECT 1 FROM raw.file_receipts r WHERE r.batch_id = t.result ->> 'batch_id')"  # its batch is gone
        " AND NOT EXISTS (SELECT 1 FROM control.approvals a WHERE a.proposal_event_id = t.id)"
    ).fetchall()
    added: list[str] = []
    for (run_id,) in runs:
        events, fault = read_database_events(connection, run_id)
        if fault is not None or check_chain(events, run_id, "the database") is not None:
            continue
        for event in events:
            if event.tool != "propose_approval" or event.result is None:
                continue
            exists = connection.execute(
                "SELECT 1 FROM control.approvals WHERE proposal_event_id = %s", (event.id,)
            ).fetchone()
            if exists:
                continue
            try:
                body = event.result
                request = ApprovalRequest.model_validate(
                    {k: body[k] for k in ApprovalRequest.model_fields if k in body}
                )
                Plan.model_validate(body["plan"])  # a proposal whose plan does not verify is not stored
            except (ValidationError, KeyError):
                continue
            # One approval per proposal EVENT: the same plan proposed again later is a new request, never a reused one.
            approval_id = f"{request.id}_{event.run_id[-6:]}n{event.seq}"
            inserted = connection.execute(
                "INSERT INTO control.approvals (id, plan_hash, step_id, action, args, evidence_event_ids, requested_at,"
                " expires_at, status, incident_id, batch_id, plan_source, plan, proposal_event_id)"
                " VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, 'pending', %s, %s, %s, %s::jsonb, %s)"
                " ON CONFLICT (id) DO NOTHING RETURNING id",
                (
                    approval_id, request.plan_hash, request.step_id, request.action, json.dumps(request.args),
                    request.evidence_event_ids, request.requested_at, request.expires_at, body.get("incident_id"),
                    body.get("batch_id"), body.get("plan_source"), json.dumps(body["plan"]), event.id,
                ),
            ).fetchone()  # fmt: skip
            if inserted:
                added.append(approval_id)
    return added


# ---------------------------------------------------------------- decisions


def decide(connection: psycopg.Connection, approval_id: str, decision: str, *, by: str, note: str = "") -> ApprovalRow:
    """Record who approved or denied. Refuses an anonymous decision and an expired or already decided request."""
    if decision not in ("approve", "deny"):
        raise ValueError("decision must be approve or deny")
    if not by.strip():
        raise ApprovalRefused("who", "a decision must say who made it (--by)")
    expire_stale(connection)
    new_status = "approved" if decision == "approve" else "denied"
    done = connection.execute(
        "UPDATE control.approvals SET status = %s, decided_by = %s, decided_at = now(), note = %s"
        " WHERE id = %s AND status = 'pending' AND expires_at > now() RETURNING id",
        (new_status, by.strip()[:80], note[:200], approval_id),
    ).fetchone()
    if done is None:
        current = get(connection, approval_id)
        if current is None:
            raise ApprovalRefused("unknown", "no such approval")
        raise ApprovalRefused(
            current.request.status, f"the approval is {current.request.status}, so it cannot be {new_status}"
        )
    row = get(connection, approval_id)
    assert row is not None
    return row


# ---------------------------------------------------------------- dispatch


def _invalidate(connection: psycopg.Connection, approval_id: str, why: str) -> None:
    connection.execute(
        "UPDATE control.approvals SET status = 'expired', note = %s WHERE id = %s AND status IN ('pending', 'approved')",
        (f"invalidated: {why}"[:200], approval_id),
    )


def _check_binding(connection: psycopg.Connection, row: ApprovalRow) -> Plan:
    """The approval covers exactly this plan, this step, this action and these arguments. Any difference invalidates it."""
    request = row.request
    try:
        plan = Plan.model_validate(row.plan)  # re-derives the hash from the contents
    except ValidationError:
        _invalidate(connection, request.id, "the stored plan does not match its hash")
        raise ApprovalRefused(
            "plan_changed", "the plan no longer matches its hash: the approval is invalidated"
        ) from None
    step = next((s for s in plan.steps if s.step_id == request.step_id), None)
    if (
        plan.hash != request.plan_hash
        or step is None
        or step.action != request.action
        or dict(step.args) != request.args
    ):
        _invalidate(connection, request.id, "the plan, action or arguments changed after the request")
        raise ApprovalRefused("plan_changed", "the plan, action or arguments changed: the approval is invalidated")
    event = connection.execute("SELECT result FROM control.trace WHERE id = %s", (row.proposal_event_id,)).fetchone()
    if event is None or (event[0] or {}).get("plan") != row.plan:
        _invalidate(connection, request.id, "the plan differs from the one in the trace")
        raise ApprovalRefused(
            "plan_changed", "the plan differs from the proposal in the trace: the approval is invalidated"
        )
    return plan


def _snapshot(connection: psycopg.Connection, approval_id: str, batch: str) -> int:
    """Copy the rows an approved action may change (this batch's staging, quarantine and published rows)."""
    tables: dict[str, list[dict[str, Any]]] = {}
    for name in ("staging.order_rows", "quarantine.order_rows", "prod.orders"):
        cursor = connection.execute(f"SELECT to_jsonb(t) FROM {name} t WHERE batch_id = %s", (batch,))  # noqa: S608
        tables[name] = [r[0] for r in cursor.fetchall()]
    connection.execute(
        "INSERT INTO control.approval_snapshots (approval_id, tables) VALUES (%s, %s::jsonb)",
        (approval_id, json.dumps(tables, default=str)),
    )
    return sum(len(v) for v in tables.values())


def _delete_prod_rows(connection: psycopg.Connection, batch: str, args: dict[str, Any]) -> dict[str, Any]:
    if args.get("table") != "orders":
        raise ApprovalRefused("unsupported", "only deleting rows of prod.orders can be run by an approval")
    done = connection.execute(
        "DELETE FROM prod.orders p USING staging.finding_rows f JOIN staging.order_rows s ON s.row_num = f.row_num"
        " WHERE f.finding_id = %s AND s.batch_id = %s AND p.batch_id = s.batch_id AND p.order_id = s.order_id",
        (args["finding_id"], batch),
    )
    return {"deleted_prod_rows": done.rowcount}


def _execute(
    connection: psycopg.Connection, settings: Settings, row: ApprovalRow, plan: Plan, outbox: Path,
    clock: Callable[[], datetime],
) -> dict[str, Any]:  # fmt: skip
    request = row.request
    step = next(s for s in plan.steps if s.step_id == request.step_id)
    batch = row.batch_id or ""
    if request.action == "purge_quarantine":
        done = connection.execute("DELETE FROM quarantine.order_rows WHERE batch_id = %s", (batch,))
        return {"purged_quarantine_rows": done.rowcount}
    if request.action == "delete_prod_rows":
        return _delete_prod_rows(connection, batch, dict(step.args))
    spec = REGISTRY[request.action]
    args = spec.args_model.model_validate(step.args)
    claimed = connection.execute(
        "INSERT INTO staging.idempotency_keys (idem_key, incident_id, step_id, action) VALUES (%s, %s, %s, %s)"
        " ON CONFLICT (idem_key) DO NOTHING RETURNING idem_key",
        (step.idempotency_key, row.incident_id or "approved", step.step_id, step.action),
    ).fetchone()
    if claimed is None:
        raise ApprovalRefused("already_ran", "this step's idempotency key was already used")
    ctx = ActionContext(connection, row.incident_id or "approved", step.idempotency_key, outbox, clock)
    spec.prepare(ctx, args)  # registers the undo (a backup of what it will change) before the action runs
    result = spec.run(ctx, args)
    connection.execute(
        "UPDATE staging.idempotency_keys SET outcome = 'done' WHERE idem_key = %s", (step.idempotency_key,)
    )
    return dict(result)


def _post_check(
    connection: psycopg.Connection, trace: TraceWriter, row: ApprovalRow, result: dict[str, Any]
) -> tuple[str, bool]:
    """Re-verify from the database, independent of the action's own account: the landed file is unchanged and, for an
    action that only moves rows, every raw row is still accounted for (staging plus quarantine)."""
    batch = row.batch_id or ""
    checks: list[dict[str, Any]] = []
    ok = True
    raw = check_raw_unchanged(connection, batch, None)
    checks.append({"name": raw.name, "passed": raw.passed, **raw.detail})
    ok = ok and raw.passed
    if row.request.action not in ("purge_quarantine", "delete_prod_rows"):
        content = connection.execute("SELECT content FROM raw.file_receipts WHERE batch_id = %s", (batch,)).fetchone()
        if content:
            rows, total = raw_file_totals(bytes(content[0]))
            conservation = check_conservation(connection, batch, rows, total)
            checks.append({"name": conservation.name, "passed": conservation.passed, **conservation.detail})
            ok = ok and conservation.passed
    event = trace.append(
        actor="control", saw=f"approval {row.request.id} ran {row.request.action}",
        decided="verified after the action" if ok else "the post-action verification FAILED",
        tool="post_check", args={"approval_id": row.request.id, "batch_id": batch},
        result={"passed": ok, "checks": checks, "action_result": result,
                "batch_state": "the batch stays held: publishing needs its own verification"},
        outcome="ok" if ok else "error", incident_id=row.incident_id,
    )  # fmt: skip
    return event.id, ok


def run_approved(
    settings: Settings,
    connection: psycopg.Connection,
    approval_id: str,
    *,
    outbox_dir: Path | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> RunReport:
    """Run an approved tier 3 action. Only the control service calls this."""
    expire_stale(connection)
    row = get(connection, approval_id)
    if row is None:
        raise ApprovalRefused("unknown", "no such approval")
    status = row.request.status
    if status != "approved":
        raise ApprovalRefused(status, f"the approval is {status}: only an approved, unexpired, unused approval runs")
    if row.request.action not in RUNNABLE_BY_CONTROL:
        raise ApprovalRefused("unsupported", f"{row.request.action} is a human migration: no approval runs it")
    plan = _check_binding(connection, row)
    # Consume it atomically BEFORE anything runs, on the database clock: an expired approval matches nothing here.
    consumed = connection.execute(
        "UPDATE control.approvals SET status = 'consumed', consumed_at = now()"
        " WHERE id = %s AND status = 'approved' AND expires_at > now() RETURNING id",
        (approval_id,),
    ).fetchone()
    if consumed is None:
        expire_stale(connection)
        now_status = (get(connection, approval_id) or row).request.status
        raise ApprovalRefused(now_status, f"the approval is {now_status}: it was used or expired before it could run")

    report = RunReport(approval_id, row.request.action)
    outbox = outbox_dir or settings.outbox_dir
    with TraceWriter(connection, settings.traces_dir) as trace:

        def note(tool: str, decided: str, args: dict[str, Any], result: dict[str, Any], outcome: str = "ok") -> str:
            event = trace.append(
                actor="control", saw=f"approval {approval_id} ({row.request.action}) was consumed at dispatch",
                decided=decided, tool=tool, args=args, result=result, outcome=outcome,  # type: ignore[arg-type]
                incident_id=row.incident_id,
            )  # fmt: skip
            report.events.append(event.id)
            return event.id

        note("approval_consumed", f"approved by {row.request.decided_by}; consumed once, now running",
             {"approval_id": approval_id, "plan_hash": row.request.plan_hash, "step_id": row.request.step_id,
              "evidence_event_ids": row.request.evidence_event_ids}, {"consumed": True})  # fmt: skip
        batch = row.batch_id or ""
        report.snapshot_rows = _snapshot(connection, approval_id, batch)
        note("approval_snapshot", "took a snapshot of the rows the action may change",
             {"approval_id": approval_id, "batch_id": batch}, {"rows": report.snapshot_rows})  # fmt: skip
        try:
            with connection.transaction():  # the action runs whole or not at all
                report.result = _execute(connection, settings, row, plan, outbox, clock)
        except (ActionError, ApprovalRefused, psycopg.Error) as error:
            note(row.request.action, "the approved action FAILED and was rolled back",
                 {"approval_id": approval_id}, {"error": type(error).__name__, "message": str(error).splitlines()[0][:200]},
                 "error")  # fmt: skip
            raise
        note(row.request.action, f"ran the approved {row.request.action} (control plane, role ns_control)",
             {"approval_id": approval_id, "step_id": row.request.step_id, **row.request.args}, report.result)  # fmt: skip
        report.post_check_event_id, report.post_check_ok = _post_check(connection, trace, row, report.result)
        connection.execute(
            "UPDATE control.approvals SET post_check_event_id = %s WHERE id = %s",
            (report.post_check_event_id, approval_id),
        )
    return report


# ---------------------------------------------------------------- what the dashboard and CLI show


def evidence_for(connection: psycopg.Connection, event_ids: list[str]) -> list[dict[str, Any]]:
    """The events an approval rests on, in the order the request lists them, ready to show next to the buttons."""
    if not event_ids:
        return []
    rows = connection.execute(
        "SELECT id, actor, tool, saw, decided, outcome, result FROM control.trace WHERE id = ANY(%s)", (event_ids,)
    ).fetchall()
    found = {r[0]: r for r in rows}
    out = []
    for event_id in event_ids:
        r = found.get(event_id)
        if r is None:
            out.append({"id": event_id, "missing": True})
            continue
        from nightshift.control.dashboard_data import scrub

        text = json.dumps(scrub(r[6]), default=str)
        out.append({"id": r[0], "actor": r[1], "tool": r[2], "saw": r[3], "decided": r[4], "outcome": r[5],
                    "result": text[:600] + ("..." if len(text) > 600 else "")})  # fmt: skip
    return out


def describe(connection: psycopg.Connection, row: ApprovalRow) -> dict[str, Any]:
    request = row.request
    gate = next((e for e in evidence_for(connection, request.evidence_event_ids) if e.get("tool") == "evaluate"), None)
    return {
        "id": request.id, "status": request.status, "action": request.action, "args": request.args,
        "step_id": request.step_id, "plan_hash": request.plan_hash, "incident_id": row.incident_id,
        "batch_id": row.batch_id, "plan_source": row.plan_source,
        "plan_steps": [{"step_id": s["step_id"], "action": s["action"], "args": s["args"], "cites": s["cites"]}
                       for s in row.plan.get("steps", [])],
        "requested_at": request.requested_at.isoformat(), "expires_at": request.expires_at.isoformat(),
        "decided_by": request.decided_by, "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "post_check_event_id": request.post_check_event_id, "note": row.note,
        "why_it_needs_approval": (gate or {}).get("decided", ""),
        "evidence": evidence_for(connection, request.evidence_event_ids),
    }  # fmt: skip
