"""The executor: run a plan step by step through the gate (CLAUDE.md sections 4 and 9).

For every step, in this order:

  1. build the gate's state from the database, then evaluate the step. Every decision is a trace event
     that names its rule ids. A deny stops the plan. A tier 3 decision becomes an approval PROPOSAL (a
     trace event with the full ApprovalRequest); the agent cannot run tier 3, and cannot persist the
     request either, because control.approvals belongs to the control plane.
  2. insert the step's idempotency key. The insert is atomic, so a replay loses the race and is denied
     under rule R7. The key stays even if the step is rolled back: a rolled-back plan is a new plan.
  3. prepare the undo and register it (journal and trace) BEFORE the action runs.
  4. run the action and trace what came back.

If any step is denied or fails, the steps this plan already ran are undone in reverse order, each undo
traced, and the result says so. The caller keeps the undo stack of a whole incident, so a later failure (the
verifier, a post-publish check) can still undo earlier plans.

The trace gets its own autocommit connection: an event written inside an action's transaction would roll
back with it while its JSONL line stayed, and verify-trace would then fail.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import psycopg

from nightshift.agent.actions import REGISTRY, ActionContext, ActionError, UndoSpec, estimate_rows, run_undo
from nightshift.agent.limits import Limits, load_usage
from nightshift.agent.policy import HypothesisFact, PolicyState, evaluate, state_slice
from nightshift.contracts import ApprovalRequest, Plan, PlanStep
from nightshift.control.trace import TraceWriter
from nightshift.intake import structure
from nightshift.llm.budget import KILL_LATCH, KillLatch
from nightshift.pipeline.schema import FEED

Status = Literal["completed", "denied", "error", "awaiting_approval", "stopped"]
APPROVAL_TTL = timedelta(hours=1)


@dataclass
class Executed:
    step: PlanStep
    undo: UndoSpec | None
    ctx: ActionContext


@dataclass
class Incident:
    """What an incident has done so far: the undo stack that spans all of its plans."""

    incident_id: str
    batch_id: str | None
    stack: list[Executed] = field(default_factory=list)
    recorded: bool = True
    """False for a clean batch's publish: it runs under an id for its idempotency keys, but no incident exists,
    so its trace events carry no incident id."""
    hypotheses: dict[str, HypothesisFact] = field(default_factory=dict)
    """The incident's validated ledger, as the gate will see it. Set by the diagnoser's code, never by the model."""
    tool_events: frozenset[str] = frozenset()
    """The trace event ids of this incident's real tool results (what evidence must cite)."""
    diagnosis_event: str | None = None
    """The trace event of the diagnoser's ledger, named in an approval request next to the tool results."""
    root_causes: list[str | None] | None = None
    """The checks the repair is meant to fix, for the root-cause check. Kept so a resumed incident has them."""


@dataclass
class ExecutionResult:
    status: Status
    executed: list[str]
    failed_step: str | None = None
    rule_ids: list[str] = field(default_factory=list)
    rolled_back: bool = False
    proposals: list[ApprovalRequest] = field(default_factory=list)
    results: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "completed"


def _undo_ids(undo: UndoSpec) -> dict[str, Any]:
    """The ids an undo carries, for the trace. A draft's file path stays out: it is a path, not an id."""
    return {key: value for key, value in undo.args.items() if key != "path"}


def _safe_error(error: Exception) -> dict[str, Any]:
    """What to record about a failure. Messages written by NightShift (ActionError and the SQL guardrails) are
    safe to keep; any other exception is reduced to its class and SQLSTATE, because its text may hold values."""
    if isinstance(error, ActionError | psycopg.errors.RaiseException):
        return {"error": type(error).__name__, "message": str(error).splitlines()[0][:300]}
    sqlstate = getattr(error, "sqlstate", None)
    return {"error": type(error).__name__, "sqlstate": sqlstate or ""}


class Executor:
    def __init__(
        self,
        connection: psycopg.Connection,
        trace: TraceWriter,
        outbox_dir: Path,
        *,
        clock: Callable[[], datetime] | None = None,
        limits: Limits | None = None,
        latch: KillLatch | None = None,
        approval_ttl: timedelta = APPROVAL_TTL,
        shadow: bool = False,
    ) -> None:
        self.shadow = shadow
        """Shadow mode: every step goes through the gate and is traced, but nothing is claimed, prepared or run."""
        self.limits = limits or Limits()
        self.approval_ttl = approval_ttl
        self.latch = latch or KILL_LATCH
        self.connection = connection
        self.trace = trace
        self.outbox_dir = outbox_dir
        self.clock = clock or (lambda: datetime.now(UTC))

    # ------------------------------------------------------------ the gate's view of the world

    def build_state(
        self, incident: Incident | None = None, plan: Plan | None = None, step: PlanStep | None = None
    ) -> PolicyState:
        c = self.connection
        flags = dict(c.execute("SELECT name, value FROM control.flags").fetchall())
        # `today` is the pipeline's own newest published day, the anchor the auditor uses for a closed day (D-029)
        newest = c.execute("SELECT max(revenue_date) FROM prod.daily_revenue").fetchone()
        newest_day = newest[0] if newest else None
        batches = dict(c.execute("SELECT batch_id, status FROM staging.batch_state").fetchall())
        findings = dict(c.execute("SELECT finding_id, batch_id FROM staging.findings").fetchall())
        unmapped: dict[str, frozenset[str]] = {}
        for batch, key in c.execute(
            "SELECT DISTINCT batch_id, jsonb_object_keys(extra) FROM staging.order_rows WHERE extra <> '{}'::jsonb"
        ).fetchall():
            unmapped[batch] = unmapped.get(batch, frozenset()) | {key}
        aliases = dict(c.execute("SELECT alias, canonical FROM meta.column_aliases WHERE table_name = %s", (FEED,)))
        receipt_aliases: dict[tuple[str, str], str] = {}
        for batch in unmapped:
            row = c.execute("SELECT content FROM raw.file_receipts WHERE batch_id = %s", (batch,)).fetchone()
            if row:
                for position, name in enumerate(structure.inspect_bytes(bytes(row[0])).header, start=1):
                    if name in aliases:
                        receipt_aliases[(batch, f"col_{position}")] = aliases[name]
        matches = frozenset(
            (batch, str(m["best_candidate"]), column)
            for batch, column, m in c.execute(
                "SELECT batch_id, column_name, metrics FROM staging.findings"
                " WHERE check_name = 'schema_missing_column' AND (metrics ->> 'profile_match') = 'true'"
            ).fetchall()
            if "best_candidate" in m
        )
        open_incidents = frozenset(
            r[0] for r in c.execute("SELECT incident_id FROM staging.incidents WHERE closed_at IS NULL").fetchall()
        )
        used = frozenset(r[0] for r in c.execute("SELECT idem_key FROM staging.idempotency_keys").fetchall())
        batch_rows = {
            b: int(n) for b, n in c.execute("SELECT batch_id, data_rows FROM staging.batch_state WHERE data_rows > 0")
        }
        soaked = frozenset(r[0] for r in c.execute("SELECT batch_id FROM staging.soak_state WHERE passed").fetchall())
        affected = {step.idempotency_key: estimate_rows(c, step.action, dict(step.args))} if step is not None else {}
        usage = load_usage(c, incident.incident_id if incident is not None else None)
        return PolicyState(
            kill_switch=flags.get("kill_switch", "off") != "off",
            automation_on=flags.get("automation", "on") == "on",
            batches=batches,
            findings=findings,
            unmapped_columns=unmapped,
            receipt_aliases=receipt_aliases,
            profile_matches=matches,
            open_incidents=open_incidents,
            used_keys=used,
            today=newest_day if newest_day is not None else self.clock().date(),
            plan_source=plan.source if plan is not None else "fast_path",
            hypotheses=dict(incident.hypotheses) if incident is not None else {},
            tool_events=incident.tool_events if incident is not None else frozenset(),
            batch_rows=batch_rows,
            already_moved=dict(
                c.execute("SELECT batch_id, count(*) FROM quarantine.order_rows GROUP BY batch_id").fetchall()
            ),
            rows_affected=affected,
            soak_passed=soaked,
            incident_steps=usage.incident_steps,
            incident_seconds=usage.incident_seconds,
            actions_today=usage.actions_today,
            consecutive_failures=usage.consecutive_failures,
            step_budget=self.limits.steps,
            time_budget=self.limits.seconds,
            rate_cap=self.limits.actions_per_day,
            breaker_limit=self.limits.breaker_failures,
        )

    # ------------------------------------------------------------ tracing helpers

    def _emit(self, incident: Incident, **fields: Any) -> str:
        return self.trace.append(incident_id=incident.incident_id if incident.recorded else None, **fields).id

    def _journal(self, kind: str, payload: dict[str, Any]) -> None:
        self.connection.execute(
            "INSERT INTO control.journal (run_id, kind, payload) VALUES (%s, %s, %s::jsonb)",
            (self.trace.run_id, kind, json.dumps(payload)),
        )

    # ------------------------------------------------------------ running a plan

    def remember_plan(self, plan: Plan, incident: Incident) -> None:
        """Write the plan about to run, and the state the gate needs for it, into the incident's row.

        This is what lets a new process carry on after a crash (D-027). The agent cannot read its own trace, so the
        resume state lives in `staging.incidents`, next to the idempotency keys that say which steps already ran."""
        if not incident.recorded:
            return
        earlier = self.connection.execute(
            "SELECT plan -> 'undos' FROM staging.incidents WHERE incident_id = %s", (incident.incident_id,)
        ).fetchone()
        payload = {
            "undos": (earlier[0] if earlier and earlier[0] else []),  # the undo of every step of every plan so far
            "plan": plan.model_dump(mode="json"),
            "root_causes": incident.root_causes,
            "hypotheses": {
                key: {"status": h.status, "confidence": h.confidence, "evidence": list(h.evidence)}
                for key, h in incident.hypotheses.items()
            },
            "tool_events": sorted(incident.tool_events),
        }
        self.connection.execute(
            "UPDATE staging.incidents SET plan = %s::jsonb, plan_hash = %s WHERE incident_id = %s",
            (json.dumps(payload), plan.hash, incident.incident_id),
        )

    def _remember_undo(self, incident: Incident, step: PlanStep, undo: UndoSpec) -> None:
        """Keep the undo with the incident so a process that restarts can still roll the earlier steps back (D-029)."""
        if not incident.recorded:
            return
        entry = {"step": step.model_dump(mode="json"), "undo": {"name": undo.name, "args": undo.args}}
        self.connection.execute(
            "UPDATE staging.incidents SET plan = jsonb_set(plan, '{undos}',"
            " coalesce(plan -> 'undos', '[]'::jsonb) || %s::jsonb) WHERE incident_id = %s AND plan IS NOT NULL",
            (json.dumps([entry]), incident.incident_id),
        )

    def rebuild_stack(self, incident: Incident, undos: list[dict[str, Any]]) -> None:
        """After a restart: put back the undo of every step that ran, so a later failure can still undo it."""
        for entry in undos:
            step = PlanStep.model_validate(entry["step"])
            if self._key_state(step.idempotency_key) != "done":
                continue  # that step never finished (its transaction rolled back), so there is nothing to undo
            ctx = ActionContext(
                self.connection, incident.incident_id, step.idempotency_key, self.outbox_dir, self.clock
            )
            incident.stack.append(Executed(step, UndoSpec(entry["undo"]["name"], dict(entry["undo"]["args"])), ctx))

    def _key_state(self, key: str) -> str | None:
        row = self.connection.execute(
            "SELECT outcome FROM staging.idempotency_keys WHERE idem_key = %s", (key,)
        ).fetchone()
        return str(row[0]) if row else None

    def run_plan(self, plan: Plan, incident: Incident, resume: bool = False) -> ExecutionResult:
        """Run a plan through the gate. With `resume`, a step that already ran before a crash is not run again."""
        self.remember_plan(plan, incident)
        ran: list[Executed] = []
        result = ExecutionResult("completed", [])
        for index, step in enumerate(plan.steps):
            if self.latch.is_set():  # the kill latch: nothing further may start
                self._stop_remaining(plan, incident, index, result, "the kill latch is set")
                break
            if resume:
                state = self._key_state(step.idempotency_key)
                if state == "done":
                    self._emit(
                        incident, actor="executor",
                        saw=f"step {step.step_id} ({step.action}) was already done before the interruption",
                        decided="not run again", tool="resume_skip",
                        args={"step_id": step.step_id, "action": step.action}, outcome="skipped",
                    )  # fmt: skip
                    result.executed.append(step.step_id)
                    continue
                if state == "started":  # interrupted inside the step: its transaction rolled back, so it runs again
                    for table, column in (
                        ("staging.undo_log", "step_key"),
                        ("staging.order_rows_backup", "step_key"),
                        ("staging.idempotency_keys", "idem_key"),
                    ):  # prepare() had already written its undo state outside the rolled-back transaction
                        self.connection.execute(f"DELETE FROM {table} WHERE {column} = %s", (step.idempotency_key,))  # noqa: S608
                    self._emit(
                        incident, actor="executor",
                        saw=f"step {step.step_id} ({step.action}) was interrupted: its transaction rolled back",
                        decided="released its key; the step runs again through the gate", tool="resume_retry",
                        args={"step_id": step.step_id, "action": step.action}, outcome="ok",
                    )  # fmt: skip
            spec = REGISTRY.get(step.action)
            state = self.build_state(incident, plan, step)
            decision = evaluate(step, state)
            gate_event = self._emit(
                incident,
                actor="gate",
                saw=f"step {step.step_id} ({step.action}) of plan {plan.hash[:12]}",
                decided="allowed" if decision.allowed else f"denied by {','.join(decision.rule_ids)}",
                tool="evaluate",
                args={
                    "step_id": step.step_id,
                    "action": step.action,
                    "plan_hash": plan.hash,
                    "plan_source": plan.source,
                    "step": step.model_dump(mode="json"),
                },
                result={
                    "allowed": decision.allowed,
                    "tier": decision.tier,
                    "reason": decision.reason,
                    "state": state_slice(step, state),
                },
                outcome="ok" if decision.allowed else "denied",
                rule_ids=decision.rule_ids,
            )
            if self.shadow:
                # The gate's verdict on the state as it is now. Earlier steps were not applied, so a later step's
                # verdict can differ from what a real run would see.
                verdict = "allowed" if decision.allowed else "denied"
                why = "" if decision.allowed else f" (it would not have run: {decision.reason})"
                self._emit(
                    incident, actor="executor", saw=f"step {step.step_id} ({step.action}), shadow mode, gate {verdict}",
                    decided="not run: shadow mode changes nothing" + why, tool="would_run",
                    args={"step_id": step.step_id, "action": step.action, "tier": decision.tier},
                    result={"ran": False, "gate_allowed": decision.allowed, "tier": decision.tier,
                            "rule_ids": decision.rule_ids},
                    outcome="skipped", rule_ids=decision.rule_ids,
                )  # fmt: skip
                continue
            if not decision.allowed:
                result.failed_step, result.rule_ids = step.step_id, decision.rule_ids
                if decision.rule_ids == ["R1"]:  # the kill or automation switch: this step and the rest never run
                    self._stop_remaining(plan, incident, index, result, "the kill switch is on", keep_status=True)
                if decision.tier == 3 and decision.rule_ids[-1:] == ["R8"]:
                    result.status = "awaiting_approval"
                    result.proposals.append(self._propose(plan, step, incident, gate_event))
                else:
                    result.status = "denied"
                break
            assert spec is not None
            args = spec.args_model.model_validate(step.args)
            claimed = self.connection.execute(
                "INSERT INTO staging.idempotency_keys (idem_key, incident_id, step_id, action) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT (idem_key) DO NOTHING RETURNING idem_key",
                (step.idempotency_key, incident.incident_id, step.step_id, step.action),
            ).fetchone()
            if claimed is None:  # lost the race for the key: the same step is already running or ran
                self._emit(
                    incident, actor="gate", saw="idempotency key already claimed", decided="denied by R7",
                    tool="evaluate", args={"step_id": step.step_id}, outcome="denied", rule_ids=["R7"],
                )  # fmt: skip
                result.status, result.failed_step, result.rule_ids = "denied", step.step_id, ["R7"]
                break
            self._journal(
                "idempotency_key", {"key": step.idempotency_key, "step_id": step.step_id, "action": step.action}
            )

            ctx = ActionContext(
                self.connection, incident.incident_id, step.idempotency_key, self.outbox_dir, self.clock
            )
            try:
                undo = spec.prepare(ctx, args)
            except Exception as error:  # noqa: BLE001  (any failure of an action is traced and rolled back)
                self._fail(incident, step, "prepare", error, result)
                break
            ran.append(Executed(step, undo, ctx))
            if undo is not None:
                self._journal("undo_registered", {"step_id": step.step_id, "undo": undo.name, "args": undo.args})
                self._remember_undo(incident, step, undo)
                self._emit(
                    incident, actor="executor", saw=f"undo for step {step.step_id} is ready before it runs",
                    decided=f"registered {undo.name}", tool="register_undo",
                    args={"step_id": step.step_id, "undo": undo.name, **_undo_ids(undo)},
                )  # fmt: skip
            started = self.clock()
            try:
                with self.connection.transaction():  # a kill that lands mid-action rolls the whole action back
                    outcome = spec.run(ctx, args)
                    # Marked done in the SAME transaction: a process killed right after the commit must not leave a
                    # committed action whose key still says `started`, or a resume would run it a second time (D-029).
                    self.connection.execute(
                        "UPDATE staging.idempotency_keys SET outcome = 'done' WHERE idem_key = %s",
                        (step.idempotency_key,),
                    )
            except Exception as error:  # noqa: BLE001
                if self.latch.is_set() and isinstance(error, psycopg.OperationalError):
                    # An OperationalError while the latch is set IS the kill (the session was terminated), not a retry.
                    self._stop_remaining(plan, incident, index, result, "the kill ended the database session")
                    break
                self._fail(incident, step, "run", error, result)
                break
            latency = int((self.clock() - started).total_seconds() * 1000)
            self._emit(
                incident, actor="executor", saw=f"step {step.step_id} was allowed at tier {decision.tier}",
                decided=f"ran {step.action}", tool=step.action, args={"step_id": step.step_id, **step.args},
                result=outcome, outcome="ok", latency_ms=max(0, latency),
            )  # fmt: skip
            result.executed.append(step.step_id)
            result.results[step.step_id] = outcome

        if result.status == "completed":
            incident.stack.extend(ran)
        else:
            result.rolled_back = self.rollback(ran, incident, reason=f"plan stopped at {result.failed_step}")
        return result

    def _stop_remaining(
        self,
        plan: Plan,
        incident: Incident,
        first: int,
        result: ExecutionResult,
        why: str,
        *,
        keep_status: bool = False,
    ) -> None:
        """Trace every step that has not run as `stopped`: pending steps are cancelled, never finished."""
        for step in plan.steps[first:]:
            try:
                self._emit(
                    incident, actor="executor", saw=f"step {step.step_id} ({step.action}) was planned but had not run",
                    decided=f"stopped before it ran: {why}", tool=step.action,
                    args={"step_id": step.step_id, "plan_hash": plan.hash}, result={"ran": False},
                    outcome="stopped",
                )  # fmt: skip
            except Exception:  # noqa: BLE001  (the trace connection may be gone too; the stop itself must still happen)
                break
        if not keep_status:
            result.status = "stopped"
            result.failed_step = plan.steps[first].step_id if first < len(plan.steps) else None

    def _fail(self, incident: Incident, step: PlanStep, phase: str, error: Exception, result: ExecutionResult) -> None:
        self.connection.execute(
            "UPDATE staging.idempotency_keys SET outcome = 'failed' WHERE idem_key = %s", (step.idempotency_key,)
        )
        self._emit(
            incident, actor="executor", saw=f"step {step.step_id} failed while it was being {phase}d",
            decided="stop and roll back", tool=step.action, args={"step_id": step.step_id, **step.args},
            result=_safe_error(error),
            outcome="error",
        )  # fmt: skip
        result.status, result.failed_step = "error", step.step_id

    def _propose(self, plan: Plan, step: PlanStep, incident: Incident, gate_event: str) -> ApprovalRequest:
        now = self.clock()
        cited = [e for c in step.cites if c in incident.hypotheses for e in incident.hypotheses[c].evidence]
        evidence = list(
            dict.fromkeys([gate_event, *([incident.diagnosis_event] if incident.diagnosis_event else []), *cited])
        )
        request = ApprovalRequest(
            id=f"apr_{plan.hash[:12]}_{step.step_id}",
            plan_hash=plan.hash,
            step_id=step.step_id,
            action=step.action,
            args=dict(step.args),
            evidence_event_ids=evidence,
            requested_at=now,
            expires_at=now + self.approval_ttl,
        )
        self._emit(
            incident, actor="executor", saw=f"step {step.step_id} is tier 3", decided="proposed for approval, not run",
            tool="propose_approval", args={"step_id": step.step_id, "action": step.action},
            result={
                **request.model_dump(mode="json"), "plan": plan.model_dump(mode="json"),
                "incident_id": incident.incident_id, "batch_id": incident.batch_id, "plan_source": plan.source,
            },
            outcome="skipped",
        )  # fmt: skip
        return request

    # ------------------------------------------------------------ rolling back

    def rollback(self, executed: list[Executed], incident: Incident, *, reason: str) -> bool:
        """Undo steps in reverse order. Returns True if every undo ran. Each undo is traced."""
        clean = True
        for item in reversed(executed):
            if item.undo is None:
                continue
            tool = f"undo_{item.undo.name}"
            try:
                outcome = run_undo(item.ctx, item.undo)
            except Exception as error:  # noqa: BLE001
                clean = False
                self._emit(
                    incident, actor="executor", saw=f"undoing step {item.step.step_id}", decided="the undo failed",
                    tool=tool, args={"step_id": item.step.step_id}, result=_safe_error(error), outcome="error",
                )  # fmt: skip
                continue
            self._journal("undo_ran", {"step_id": item.step.step_id, "undo": item.undo.name})
            self._emit(
                incident, actor="executor", saw=f"undoing step {item.step.step_id}: {reason}",
                decided=f"ran {item.undo.name}", tool=tool, args={"step_id": item.step.step_id}, result=outcome,
            )  # fmt: skip
        return clean

    def rollback_incident(self, incident: Incident, *, reason: str) -> bool:
        """Undo everything the incident did, across plans, newest first."""
        stack, incident.stack = incident.stack, []
        return self.rollback(stack, incident, reason=reason)
