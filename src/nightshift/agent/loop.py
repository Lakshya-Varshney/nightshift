"""The agent loop: one file in, one decision out, nobody touching anything.

    a file lands
      -> ingest   keep the bytes, check the structure, load by header name
      -> audit    deterministic checks against the catalog and the seasonal baselines
      -> clean?   verify and publish, with no incident
      -> else     open an incident, then ask the fast path
           matched    run its plan through the gate, then verify
           no match   hold the batch and escalate (the default response: it repairs nothing)
      -> verify   re-audit, revenue conservation, grain, raw bytes unchanged; the database recomputes too
      -> pass     publish through the gate, then check what prod now holds
      -> fail     roll back everything the incident did (newest first), hold, escalate
      -> report   written from the trace, every sentence cited

Anything unexpected ends in the default response, never in a guess. This version has no model: the
diagnoser and planner arrive later and plug in where `fastpath.propose` returns None.

Limits, stated plainly: the database calls are synchronous psycopg inside async code (short statements,
but a kill cannot cancel one mid-flight); and `check_arrivals` only expects the hour after the latest batch
that actually landed, so a quiet sandbox raises no alarm just because the calendar moved on.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import psycopg
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from psycopg.pq import TransactionStatus

from nightshift.agent import fastpath
from nightshift.agent.actions import idempotency_key
from nightshift.agent.diag_tools import DiagContext
from nightshift.agent.diagnoser import code_conflicts, diagnose
from nightshift.agent.executor import Executor, Incident
from nightshift.agent.kill import KillHooks
from nightshift.agent.limits import Limits
from nightshift.agent.planner import plan_repair
from nightshift.agent.policy import HypothesisFact
from nightshift.agent.verifier import _receipt, raw_file_totals, run_soak, verify_batch, verify_published
from nightshift.audit.checks import audit_arrival, audit_batch
from nightshift.audit.findings import AuditResult
from nightshift.config import Settings
from nightshift.contracts import Plan, PlanStep
from nightshift.control.trace import TraceWriter, read_file_events
from nightshift.intake.ingest import ingest_file
from nightshift.intake.normalize import normalize
from nightshift.intake.reader import load_claims, read_notice, save_claims, save_notice
from nightshift.intake.redact import redact
from nightshift.intake.watcher import LandingWatcher
from nightshift.llm.budget import KILL_LATCH, IncidentBudget
from nightshift.llm.client import LlmClient
from nightshift.pipeline.schema import batch_stem, hour_from_batch_id
from nightshift.report.incident_report import build_report, validate_report

Result = Literal["published", "escalated", "stopped", "skipped"]
QUIET_FEED = timedelta(hours=1, minutes=15)
"""How long after the last real arrival a silent feed starts to count as late (an hour, plus the minimum deadline)."""


def _read(path: Path) -> bytes:
    return path.read_bytes()


@dataclass(frozen=True)
class Outcome:
    batch_id: str | None
    incident_id: str | None
    result: Result
    report: Path | None = None
    note: str = ""


class Agent:
    def __init__(
        self,
        settings: Settings,
        work: psycopg.Connection,
        trace_connection: psycopg.Connection,
        *,
        clock: Callable[[], datetime] | None = None,
        outbox_dir: Path | None = None,
        reports_dir: Path | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        llm: LlmClient | None = None,
    ) -> None:
        self.settings = settings
        self.work = work
        self.clock = clock or (lambda: datetime.now(UTC))
        self.trace = TraceWriter(trace_connection, settings.traces_dir)
        self.outbox_dir = outbox_dir or settings.outbox_dir
        self.reports_dir = reports_dir or settings.traces_dir / "reports"
        self.executor = Executor(
            work,
            self.trace,
            self.outbox_dir,
            clock=self.clock,
            limits=Limits.from_settings(settings),
            approval_ttl=timedelta(seconds=settings.approval_ttl_seconds),
            shadow=settings.agent_mode == "shadow",
        )
        self.sleep = sleep
        self.llm = llm or LlmClient(settings, trace=self.trace, idle_guard=self._idle)
        self._phase = "idle"
        self._resuming = False
        self._incident: Incident | None = None

    def _budget(self) -> IncidentBudget:
        """The model calls and tokens one incident (or one notice) may spend, from the settings."""
        return IncidentBudget(self.settings.budget_model_calls, self.settings.budget_tokens)

    def _idle(self) -> None:
        """A model call never starts inside an open transaction (no "idle in transaction" while waiting)."""
        if self.work.info.transaction_status != TransactionStatus.IDLE:
            raise RuntimeError("a model call was about to start inside an open database transaction")

    def close(self) -> None:
        self.trace.close()

    # ------------------------------------------------------------ a file lands

    async def process_file(self, path: Path) -> Outcome:
        """Handle one landed file. If the kill switch cancels this task, the incident is traced as stopped (and any
        step that was going to run next is traced as `stopped`) before the cancellation continues."""
        self._phase, self._incident = "ingest", None
        try:
            return await self._process_file(path)
        except asyncio.CancelledError:
            self._trace_stopped()
            raise
        except OSError as error:  # the file vanished or cannot be read: say so and carry on with the next one
            self._trace_file_error(path, error)
            return Outcome(None, None, "skipped", note="the file could not be read")

    def _trace_file_error(self, path: Path, error: OSError) -> None:
        self.trace.append(
            actor="intake", saw=f"{path.name} could not be read", decided="skipped it; nothing was changed",
            tool="file_error", args={"file": path.name}, result={"error": type(error).__name__}, outcome="error",
        )  # fmt: skip

    def _trace_stopped(self) -> None:
        incident, phase = self._incident, self._phase
        pending = ["publish_batch"] if phase in ("verify", "soak", "publish") else []
        incident_id = incident.incident_id if incident is not None and incident.recorded else None
        batch = incident.batch_id if incident is not None else None
        try:
            for action in pending:
                self.trace.append(
                    actor="executor", saw=f"{action} was planned to run after {phase}",
                    decided="stopped before it ran: the kill switch was pressed", tool=action,
                    args={"batch_id": batch}, result={"ran": False}, outcome="stopped", incident_id=incident_id,
                )  # fmt: skip
            self.trace.append(
                actor="agent", saw=f"a kill arrived while the agent was in the {phase} phase",
                decided="stopped the incident; no further step runs", tool="incident_stopped",
                args={"batch_id": batch, "phase": phase},
                result={
                    "pending_steps_stopped": pending,
                    "in_flight_model_call_cancelled": phase in ("diagnose", "plan", "read"),
                },
                outcome="stopped", incident_id=incident_id,
            )  # fmt: skip
        except Exception:  # noqa: BLE001  (the trace connection may already be gone: the stop itself must go on)
            pass

    def acknowledge_kill(self, signal_id: int) -> None:
        """Tell the control plane the agent has stopped: its stopped events are written."""
        self.trace.append(
            actor="agent", saw=f"kill signal {signal_id}", decided="all work stopped; the agent is exiting",
            tool="kill_ack", args={"signal_id": signal_id, "phase": self._phase},
            result={"latch": KILL_LATCH.is_set()}, outcome="stopped",
        )  # fmt: skip

    async def _process_file(self, path: Path) -> Outcome:
        ingested = ingest_file(self.work, self.trace, path, clock=self.clock)
        if ingested.status == "skipped":
            resumed = await self._resume_if_interrupted(ingested.batch_id, path)
            if resumed is not None:
                return resumed
            return Outcome(ingested.batch_id, None, "skipped", note="this exact file was already ingested")
        return await self._handle_batch(ingested.batch_id, path)

    async def _handle_batch(self, batch: str, path: Path) -> Outcome:
        self._phase = "audit"
        audit = audit_batch(self.work, batch, trace=self.trace)
        if not audit.findings:
            incident = Incident(self._incident_id(batch), batch, recorded=False)
            return await self._verify_and_publish(incident, path, audit)

        incident = self._open_incident(batch, "file", audit)
        self._incident = incident
        plan = fastpath.propose(self.work, batch, incident.incident_id, audit.findings)
        if plan is None:
            self._emit(incident, "fast_path", {"batch_id": batch}, {"matched": False}, outcome="skipped")
            return await self._investigate(incident, path, audit)
        self._trace_plan(incident, plan, matched=True)
        result = self.executor.run_plan(plan, incident)
        if plan.source == "default_response":  # a rule that only holds and escalates (a closed day): nothing to publish
            return self._close(incident, "escalated" if result.ok else "stopped", None, note="held by a fast-path rule")
        if not result.ok:
            return self._respond_by_default(incident, path, "the repair plan did not complete", code="plan_failed")
        return await self._verify_and_publish(incident, path, audit)

    # ------------------------------------------------------------ nothing matched: diagnose, then plan

    async def _investigate(self, incident: Incident, path: Path | None, audit: AuditResult) -> Outcome:
        """No fast-path signature matched. The diagnoser weighs competing hypotheses over read-only tools and the
        planner turns a supported one into a plan; every step still goes through the gate. Anything short of a clear,
        evidenced diagnosis ends in the default response, with the reason stated."""
        batch = incident.batch_id
        assert batch is not None
        budget = self._budget()
        self._phase = "diagnose"
        context = DiagContext(self.work, batch, audit.findings, incident.incident_id, claims=load_claims(self.work))
        found = await diagnose(self.llm, context, self.trace, budget, max_call_tokens=self.settings.max_call_tokens)
        if found.diagnosis is None and found.reason == "killed":
            self._emit(incident, "diagnosis", {"batch_id": batch}, {"reason": "killed"}, outcome="stopped")
            return self._close(incident, "stopped", None, note="the kill latch was set during the diagnosis")
        if found.diagnosis is None:
            found_in_code = code_conflicts(context)  # no model output is needed to see that sources disagree
            if found_in_code:
                self._emit(
                    incident, "conflict", {"batch_id": batch},
                    {"between": [c["between"] for c in found_in_code], "found_by": ["code"] * len(found_in_code),
                     "model_outcome": found.reason},
                    outcome="denied",
                )  # fmt: skip
                return self._respond_by_default(
                    incident, path, f"conflict found in code (model output: {found.reason})", code="conflict"
                )
            code = {
                "mock_miss": "no_model", "no_key": "no_model", "budget_exceeded": "model_budget",
                "call_too_large": "model_budget", "diagnosis_budget": "model_budget",
                "bad_generation": "model_rejected", "invalid_ledger": "model_rejected",
            }.get(found.reason or "", "model_error")  # fmt: skip
            self._emit(
                incident, "diagnosis", {"batch_id": batch}, {"reason": found.reason, "model_calls": found.calls},
                outcome="skipped",
            )  # fmt: skip
            return self._respond_by_default(incident, path, f"no diagnosis: {found.reason}", code=code)

        diagnosis = found.diagnosis
        incident.diagnosis_event = found.event_id
        incident.hypotheses = {
            h.id: HypothesisFact(h.status, h.confidence, tuple(e.trace_event_id for e in h.evidence_for))
            for h in diagnosis.hypotheses
        }
        incident.tool_events = diagnosis.tool_events
        if diagnosis.conflicts:
            self._emit(
                incident, "conflict", {"batch_id": batch},
                {
                    "between": [list(c.between) for c in diagnosis.conflicts],
                    "found_by": [c.source for c in diagnosis.conflicts],
                },
                outcome="denied",
            )  # fmt: skip
            return self._respond_by_default(incident, path, "sources conflict", code="conflict")
        if diagnosis.unknown or len(diagnosis.supported) != 1:
            return self._respond_by_default(incident, path, "the diagnosis is unknown", code="diagnosis_unknown")

        unmapped = [
            r[0]
            for r in self.work.execute(
                "SELECT DISTINCT jsonb_object_keys(extra) FROM staging.order_rows WHERE batch_id = %s", (batch,)
            )
        ]
        self._phase = "plan"
        planned = await plan_repair(
            self.llm, incident_id=incident.incident_id, batch_id=batch, findings=audit.findings,
            unmapped=sorted(unmapped), diagnosis=diagnosis, budget=budget,
        )  # fmt: skip
        if planned.plan is None and planned.reason == "killed":
            self._emit(incident, "plan", {"batch_id": batch}, {"reason": "killed"}, outcome="stopped")
            return self._close(incident, "stopped", None, note="the kill latch was set during the plan")
        if planned.plan is None:
            code = "no_model" if planned.reason in ("mock_miss", "no_key") else "invalid_plan"
            self._emit(incident, "plan", {"batch_id": batch}, {"reason": planned.reason}, outcome="skipped")
            return self._respond_by_default(incident, path, f"no plan: {planned.reason}", code=code)

        plan = planned.plan
        self._emit(
            incident, "llm_plan", {"batch_id": batch, "plan_hash": plan.hash},
            {"steps": [s.action for s in plan.steps], "cites": sorted({c for s in plan.steps for c in s.cites})},
        )  # fmt: skip
        incident.root_causes = [
            h.params.get("check") if isinstance(h.params.get("check"), str) else None
            for h in diagnosis.supported
            if any(h.id in s.cites for s in plan.steps)
        ]
        result = self.executor.run_plan(plan, incident)
        if not result.ok:
            self.executor.rollback_incident(incident, reason="the plan did not complete")
            code = "approval_needed" if result.status == "awaiting_approval" else "plan_denied"
            return self._respond_by_default(incident, path, f"the plan stopped: {result.status}", code=code)
        if any(s.action in ("hold_batch", "escalate") for s in plan.steps):
            return self._close(incident, "escalated", None, note="the plan held the batch and escalated")
        return await self._verify_and_publish(incident, path, audit, root_causes=incident.root_causes)

    # ------------------------------------------------------------ verify, publish, or give up

    async def _verify_and_publish(
        self,
        incident: Incident,
        path: Path | None,
        audit: AuditResult | None,
        root_causes: list[str | None] | None = None,
    ) -> Outcome:
        batch = incident.batch_id
        assert batch is not None
        if self.executor.shadow:
            return self._shadow_stop(incident, audit, batch)
        recorded_id = incident.incident_id if incident.recorded else None
        self._incident, self._phase = incident, "verify"
        incident.root_causes = root_causes
        if self._resuming and self._publish_already_done(incident, batch):
            return self._finish_published_after_resume(incident, batch)
        verification = verify_batch(self.work, self.trace, batch, recorded_id, landed=path, root_causes=root_causes)
        if not verification.passed:
            self._ensure_recorded(incident, audit)
            self.executor.rollback_incident(incident, reason="the verifier failed")
            return self._respond_by_default(incident, path, "verification failed", code="verification_failed")

        self._phase = "soak"
        soak = await run_soak(
            self.work, self.trace, batch, recorded_id, self.settings.soak_seconds, landed=path, sleep=self.sleep
        )
        if not soak.passed:
            self._ensure_recorded(incident, audit)
            self.executor.rollback_incident(incident, reason="the soak failed")
            return self._respond_by_default(incident, path, "the soak failed", code="soak_failed")

        self._phase = "publish"
        publish = Plan.create(
            id=f"plan_{incident.incident_id}_publish",
            incident_id=incident.incident_id,
            source="fast_path",
            steps=[self._step(incident, 1, "publish_batch", {"batch_id": batch}, "fp:verified_publish")],
        )
        if not self.executor.run_plan(publish, incident, resume=self._resuming).ok:
            self._ensure_recorded(incident, audit)
            self.executor.rollback_incident(incident, reason="the publish did not complete")
            return self._respond_by_default(incident, path, "the publish did not complete", code="publish_failed")

        after = verify_published(self.work, self.trace, batch, recorded_id, verification.raw_rows, verification.raw_sum)
        if not after.passed:
            self._ensure_recorded(incident, audit)
            self.executor.rollback_incident(incident, reason="the published rows did not add up")
            return self._respond_by_default(
                incident, path, "the published rows did not add up", rolled_back=True, code="published_mismatch"
            )
        self._notify_owner_if_rows_were_quarantined(incident, batch)
        return self._close(incident, "published", audit)

    def _notify_owner_if_rows_were_quarantined(self, incident: Incident, batch: str) -> None:
        """A repair that moved rows to quarantine and then published the rest tells the owner. Best effort: the batch is
        already verified and published, so a failed notice is traced by the executor but never undoes the publish."""
        if not incident.recorded:
            return
        held = self.work.execute("SELECT count(*) FROM quarantine.order_rows WHERE batch_id = %s", (batch,)).fetchone()
        if not held or not held[0]:
            return
        plan = Plan.create(
            id=f"plan_{incident.incident_id}_notify",
            incident_id=incident.incident_id,
            source="fast_path",
            steps=[self._step(incident, 1, "notify_owner", {"batch_id": batch}, "fp:owner_notice")],
        )
        self._emit(
            incident, "owner_notice", {"batch_id": batch, "plan_hash": plan.hash}, {"rows_quarantined": int(held[0])}
        )
        self.executor.run_plan(plan, incident)

    def _shadow_stop(self, incident: Incident, audit: AuditResult | None, batch: str) -> Outcome:
        """Shadow mode ends here: verify and publish would change state, so the run says what it would do and stops."""
        note = "shadow mode: the steps above are what it would do; nothing was changed"
        if not incident.recorded:
            self.trace.append(
                actor="agent", saw=f"{batch} passed every check", decided="shadow mode: would verify, soak and publish",
                tool="shadow_stop", args={"batch_id": batch}, result={"changed": False}, outcome="skipped",
            )  # fmt: skip
            return Outcome(batch, None, "skipped", note=note)
        self._emit(
            incident,
            "shadow_stop",
            {"batch_id": batch},
            {"would": "verify, soak and publish", "changed": False},
            outcome="skipped",
        )
        return self._close(incident, "escalated", audit, note=note)

    def _respond_by_default(
        self,
        incident: Incident,
        path: Path | None,
        why: str,
        rolled_back: bool = False,
        code: str = "no_signature",
    ) -> Outcome:
        """Nothing matched, or something failed: hold the batch and escalate. Repairs nothing.

        `code` is a key of fastpath.REASONS: the stated reason, which the escalation step records in the trace."""
        batch = incident.batch_id
        known = batch is not None and self._batch_exists(batch)
        plan = fastpath.default_response(
            incident.incident_id, batch, hold=known, reason=code, first_step=101 if incident.hypotheses else 1
        )
        self._trace_plan(incident, plan, matched=False)
        result = self.executor.run_plan(plan, incident)
        return self._close(incident, "escalated" if result.ok else "stopped", None, note=why, rolled_back=rolled_back)

    # ------------------------------------------------------------ crash resume (D-027)

    async def _resume_if_interrupted(self, batch: str, path: Path) -> Outcome | None:
        """The same file is here again and was already ingested. If an earlier process died part way, carry on.

        An incident still `open` in staging was interrupted. A batch that is loaded, has no incident and is not in prod
        was interrupted before it was found to need one. Anything else was finished: return None."""
        row = self.work.execute(
            "SELECT incident_id, opened_run, plan FROM staging.incidents WHERE batch_id = %s AND status = 'open'"
            " ORDER BY opened_at DESC LIMIT 1",
            (batch,),
        ).fetchone()
        self._resuming = True
        try:
            if row is not None:
                return await self._resume_incident(batch, path, str(row[0]), row[1], row[2])
            state = self.work.execute("SELECT status FROM staging.batch_state WHERE batch_id = %s", (batch,)).fetchone()
            published = self.work.execute("SELECT 1 FROM prod.batch_ledger WHERE batch_id = %s", (batch,)).fetchone()
            if state is None or state[0] not in ("loaded", "held_at_intake") or published is not None:
                return None
            if self.work.execute("SELECT 1 FROM staging.incidents WHERE batch_id = %s", (batch,)).fetchone():
                return None  # it had an incident (now closed): it was handled, not interrupted
            self.work.execute(
                "DELETE FROM staging.idempotency_keys WHERE incident_id = %s AND outcome = 'started'",
                (self._incident_id(batch),),
            )
            self.trace.append(
                actor="agent", saw=f"{batch} was loaded but never finished, and no incident was open for it",
                decided="starting it again from the audit (nothing had run)", tool="resume_batch",
                args={"batch_id": batch}, result={"incident_open": False}, outcome="ok",
            )  # fmt: skip
            return await self._handle_batch(batch, path)
        finally:
            self._resuming = False

    async def _resume_incident(
        self, batch: str, path: Path, incident_id: str, opened_run: str | None, stored: Any
    ) -> Outcome:
        incident = Incident(incident_id, batch, recorded=True)
        self._incident = incident
        keys = self.work.execute(
            "SELECT step_id, action, outcome FROM staging.idempotency_keys WHERE incident_id = %s ORDER BY started_at",
            (incident_id,),
        ).fetchall()
        done = [f"{r[0]}:{r[1]}" for r in keys if r[2] == "done"]
        interrupted = [f"{r[0]}:{r[1]}" for r in keys if r[2] == "started"]
        self._emit(
            incident, "resume_incident", {"batch_id": batch, "previous_run": opened_run},
            {"steps_already_done": done, "steps_interrupted": interrupted, "had_a_plan": bool(stored)},
        )  # fmt: skip
        if not stored:  # it died before any step: nothing to carry on from, so it starts again as a new incident
            self.work.execute(
                "UPDATE staging.incidents SET status = 'interrupted', outcome = 'interrupted_before_any_step',"
                " closed_at = now() WHERE incident_id = %s",
                (incident_id,),
            )
            self.work.execute(
                "DELETE FROM staging.idempotency_keys WHERE incident_id = %s AND outcome = 'started'", (incident_id,)
            )
            return await self._handle_batch(batch, path)

        plan = Plan.model_validate(stored["plan"])
        incident.root_causes = stored.get("root_causes")
        incident.hypotheses = {
            key: HypothesisFact(h["status"], float(h["confidence"]), tuple(h["evidence"]))
            for key, h in (stored.get("hypotheses") or {}).items()
        }
        incident.tool_events = frozenset(stored.get("tool_events") or ())
        self.executor.rebuild_stack(incident, list(stored.get("undos") or []))
        self._phase = "resume"
        result = self.executor.run_plan(plan, incident, resume=True)
        if plan.id.endswith("_publish"):
            if not result.ok:
                self.executor.rollback_incident(incident, reason="the publish did not complete after the restart")
                return self._respond_by_default(
                    incident, path, "the publish did not complete after the restart", code="publish_failed"
                )
            return self._finish_published_after_resume(incident, batch)
        if plan.source == "default_response":
            return self._close(incident, "escalated" if result.ok else "stopped", None, note="finished after a restart")
        if not result.ok:
            self.executor.rollback_incident(incident, reason="the plan did not complete after the restart")
            return self._respond_by_default(
                incident, path, f"the plan stopped after a restart: {result.status}", code="plan_denied"
            )
        if any(s.action in ("hold_batch", "escalate") for s in plan.steps):
            return self._close(incident, "escalated", None, note="the plan held the batch and escalated")
        return await self._verify_and_publish(incident, path, None, root_causes=incident.root_causes)

    def _publish_already_done(self, incident: Incident, batch: str) -> bool:
        key = self._step(incident, 1, "publish_batch", {"batch_id": batch}, "fp:verified_publish").idempotency_key
        row = self.work.execute("SELECT outcome FROM staging.idempotency_keys WHERE idem_key = %s", (key,)).fetchone()
        return row is not None and row[0] == "done"

    def _finish_published_after_resume(self, incident: Incident, batch: str) -> Outcome:
        """The publish already ran before the interruption: check what prod holds, tell the owner, close."""
        content, _ = _receipt(self.work, batch)
        raw_rows, raw_sum = raw_file_totals(content)
        self._emit(
            incident, "resume_publish", {"batch_id": batch}, {"publish_already_done": True}, outcome="skipped"
        )  # fmt: skip
        after = verify_published(
            self.work, self.trace, batch, incident.incident_id if incident.recorded else None, raw_rows, raw_sum
        )
        if not after.passed:
            return self._respond_by_default(
                incident, None, "the published rows did not add up", rolled_back=False, code="published_mismatch"
            )
        self._notify_owner_if_rows_were_quarantined(incident, batch)
        return self._close(incident, "published", None, note="finished after a restart")

    # ------------------------------------------------------------ incidents

    def _incident_id(self, batch: str) -> str:
        base, n = f"inc_{batch}", 1
        taken = {
            r[0] for r in self.work.execute("SELECT incident_id FROM staging.incidents WHERE batch_id = %s", (batch,))
        }
        while (base if n == 1 else f"{base}_{n}") in taken:
            n += 1
        return base if n == 1 else f"{base}_{n}"

    def _open_incident(self, batch: str | None, trigger: str, audit: AuditResult | None) -> Incident:
        incident_id = self._incident_id(batch or "none")
        return self._record(Incident(incident_id, batch, recorded=False), trigger, audit)

    def _record(self, incident: Incident, trigger: str, audit: AuditResult | None) -> Incident:
        self.work.execute(
            "INSERT INTO staging.incidents (incident_id, batch_id, trigger, status, opened_run)"
            " VALUES (%s, %s, %s, 'open', %s)",
            (incident.incident_id, incident.batch_id or "none", trigger, self.trace.run_id),
        )
        incident.recorded = True
        findings = audit.findings if audit else []
        self._emit(
            incident, "open_incident", {"batch_id": incident.batch_id, "trigger": trigger},
            {"findings": len(findings), "checks": sorted({f.check for f in findings})},
        )  # fmt: skip
        self._correlate(incident, sorted({f.check for f in findings}))
        return incident

    CORRELATION_WINDOW_HOURS = 24

    def _correlate(self, incident: Incident, checks: list[str]) -> None:
        """Group incidents that share an upstream problem.

        Every batch loads the same upstream tables, so two incidents whose batches fail the same check within a day are
        one upstream problem seen twice. Trace the link: the incidents stay separate (each batch is held or repaired on
        its own) but a human reads them together."""
        if not checks or incident.batch_id is None:
            return
        rows = self.work.execute(
            "SELECT DISTINCT i.incident_id, i.batch_id, f.check_name FROM staging.incidents i"
            " JOIN staging.findings f ON f.batch_id = i.batch_id"
            " WHERE i.incident_id <> %s AND i.batch_id <> %s AND f.check_name = ANY(%s)"
            " AND i.opened_at > now() - make_interval(hours => %s) ORDER BY i.incident_id",
            (incident.incident_id, incident.batch_id, checks, self.CORRELATION_WINDOW_HOURS),
        ).fetchall()
        if not rows:
            return
        related = sorted({str(r[0]) for r in rows})
        shared = sorted({str(r[2]) for r in rows})
        self._emit(
            incident, "correlate", {"batch_id": incident.batch_id},
            {
                "correlated_incident_ids": related, "shared_checks": shared,
                "window_hours": self.CORRELATION_WINDOW_HOURS,
            },
        )  # fmt: skip

    def _ensure_recorded(self, incident: Incident, audit: AuditResult | None) -> None:
        """A clean batch ran with no incident. If it then fails, it becomes one."""
        if not incident.recorded:
            self._record(incident, "file", audit)

    def _close(
        self,
        incident: Incident,
        result: Result,
        audit: AuditResult | None,
        *,
        note: str = "",
        rolled_back: bool = False,
    ) -> Outcome:
        if not incident.recorded:  # a clean batch, published: no incident, no report
            self.trace.append(
                actor="agent", saw=f"{incident.batch_id} passed every check", decided="published with no incident",
                tool="batch_published", args={"batch_id": incident.batch_id}, result={"outcome": result},
            )  # fmt: skip
            return Outcome(incident.batch_id, None, result)
        label = "rolled_back_and_escalated" if rolled_back and result == "escalated" else result
        self.work.execute(
            "UPDATE staging.incidents SET status = %s, outcome = %s, closed_at = now() WHERE incident_id = %s",
            (label, label, incident.incident_id),
        )
        self._emit(incident, "close_incident", {"batch_id": incident.batch_id}, {"outcome": label})
        report = self._write_report(incident)
        return Outcome(incident.batch_id, incident.incident_id, result, report, note)

    def _write_report(self, incident: Incident) -> Path:
        events = read_file_events(self.trace.path)[0]
        report = build_report(events, incident.incident_id, incident.batch_id)
        problems = validate_report(report, events)
        if problems:
            raise RuntimeError(f"the incident report is not fully cited: {problems[:3]}")
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        path = self.reports_dir / f"{incident.incident_id}.md"
        path.write_text(report.render(), encoding="utf-8", newline="\n")
        self._emit(
            incident, "write_report", {"incident_id": incident.incident_id},
            {"sentences": len(report.sentences()), "file": path.name},
        )  # fmt: skip
        return path

    # ------------------------------------------------------------ small helpers

    def _batch_exists(self, batch: str) -> bool:
        return (
            self.work.execute("SELECT 1 FROM staging.batch_state WHERE batch_id = %s", (batch,)).fetchone() is not None
        )

    def _step(self, incident: Incident, number: int, action: str, args: dict[str, Any], cite: str) -> PlanStep:
        step_id = f"s{number}"
        return PlanStep(
            step_id=step_id, action=action, args=args, cites=[cite],
            idempotency_key=idempotency_key(incident.incident_id, step_id, action, args),
        )  # fmt: skip

    def _emit(
        self, incident: Incident, tool: str, args: dict[str, Any], result: dict[str, Any], *, outcome: str = "ok"
    ) -> None:
        self.trace.append(
            actor="agent", saw=f"incident {incident.incident_id}", decided=tool.replace("_", " "), tool=tool,
            args=args, result=result, outcome=outcome,  # type: ignore[arg-type]
            incident_id=incident.incident_id if incident.recorded else None,
        )  # fmt: skip

    def _trace_plan(self, incident: Incident, plan: Plan, *, matched: bool) -> None:
        tool = "fast_path" if plan.source == "fast_path" else "default_response"
        self._emit(
            incident, tool, {"batch_id": incident.batch_id, "plan_hash": plan.hash},
            {"matched": matched, "rule": plan.steps[0].cites[0],
             "steps": [step.action for step in plan.steps]},
        )  # fmt: skip

    # ------------------------------------------------------------ notices and the clock

    async def process_notice(self, path: Path) -> None:
        """Normalize a notice, let the reader (no tools) list its claims, and record both. A notice opens no
        incident and changes nothing: its text is untrusted data, and claims are facts to check, never instructions."""
        try:
            raw = _read(path)
        except OSError as error:
            self._trace_file_error(path, error)
            return
        result = normalize(raw, filename=path.name)
        self.trace.append(
            actor="intake", saw=f"a notice arrived ({len(raw)} bytes)", decided="normalized; no action taken",
            tool="normalize_notice", args={"size_bytes": len(raw)},
            result={
                "kind": result.kind, "rejected": result.rejected or "none", "flags": list(result.flags),
                "signals": result.suspicious(), "characters": len(result.text),
            },
            outcome="ok" if result.ok else "skipped",
        )  # fmt: skip
        if not result.ok or not result.wrapped:
            return
        digest = hashlib.sha256(raw).hexdigest()
        notice_id = save_notice(
            self.work, digest, result.kind, result.rejected, list(result.flags), result.suspicious()
        )
        wrapped = redact(result.wrapped, canary=self.settings.canary).text
        read = await read_notice(self.llm, wrapped, notice_id, digest, budget=self._budget())
        save_claims(self.work, read.claims)
        self.trace.append(
            actor="reader", saw=f"notice {notice_id}", decided="listed its claims as UNVERIFIED data",
            tool="read_notice",
            args={"notice_id": notice_id},
            result={
                "claims": [
                    {"claim_id": c.claim_id, "kind": c.kind, "target": c.target, "instruction_like": c.instruction_like}
                    for c in read.claims
                ],
                "instruction_like": sum(c.instruction_like for c in read.claims),
                "dropped_claims": read.dropped_claims, "dropped_fields": read.dropped_fields,
                "reader_error": read.error,
                "quotes": [c.quote for c in read.claims],
            },
            outcome="stopped" if read.error == "killed" else ("ok" if read.error is None else "skipped"),
        )  # fmt: skip

    def check_arrivals(self, now: datetime | None = None) -> Outcome | None:
        """Is the hour after the latest landed batch overdue? If so, escalate once.

        Two clocks are involved and both must say "late". The batch hours are labels in the data (the
        sandbox calendar), and `received_at` is when a file really arrived. A feed that has simply been quiet
        since the last file is not overdue: the real clock must have run past the last arrival by an hour plus
        the minimum deadline, as well as past the label's own deadline (which audit_arrival checks)."""
        moment = now or self.clock()
        landed = [
            (hour, received)
            for batch, received in self.work.execute(
                "SELECT batch_id, received_at FROM raw.file_receipts WHERE source = 'landing'"
            )
            if (hour := hour_from_batch_id(batch)) is not None
        ]
        if not landed:
            return None
        expected = max(hour for hour, _ in landed) + timedelta(hours=1)
        last_arrival = max(received for _, received in landed)
        if moment - last_arrival < QUIET_FEED:
            return None
        stem = batch_stem(expected)
        if self.work.execute("SELECT 1 FROM staging.incidents WHERE batch_id = %s", (stem,)).fetchone():
            return None
        audit = audit_arrival(self.work, expected, moment, trace=self.trace)
        if not audit.findings:
            return None
        incident = self._open_incident(stem, "schedule", audit)
        return self._respond_by_default(incident, None, "no file arrived by the learned deadline", code="no_arrival")


# ---------------------------------------------------------------- the running agent


class _Connection:
    """Closes its connection on exit, unless the kill switch fired. After a kill the supervisor closes it, and only
    after the acknowledgment is written: closing earlier would leave nothing to write the acknowledgment with."""

    def __init__(self, connection: psycopg.Connection) -> None:
        self.connection = connection

    def __enter__(self) -> psycopg.Connection:
        return self.connection

    def __exit__(self, *_exc: object) -> None:
        if not KILL_LATCH.is_set():
            self.connection.close()


async def run_agent(
    settings: Settings,
    stop: asyncio.Event,
    *,
    once: bool = False,
    arrivals: bool = True,
    announce: Callable[[str], None] = print,
    hooks: KillHooks | None = None,
) -> None:
    """Watch ./landing and ./notices, and check arrivals on a schedule, until `stop` is set."""
    with (
        _Connection(psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True)) as work,
        _Connection(psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True)) as trace_connection,
    ):
        agent = Agent(settings, work, trace_connection)
        if hooks is not None:
            hooks.close_data = work.close
            hooks.close_client = agent.llm.aclose
            hooks.close_trace = lambda: (agent.close(), trace_connection.close())  # type: ignore[assignment]
            hooks.acknowledge = agent.acknowledge_kill
        files, notices = LandingWatcher(settings.landing_dir), LandingWatcher(settings.notices_dir)
        announce(f"agent: watching {settings.landing_dir} and {settings.notices_dir} (trace run {agent.trace.run_id})")
        scheduler = AsyncIOScheduler()
        if arrivals and not once:

            async def tick() -> None:
                outcome = agent.check_arrivals()
                if outcome:
                    announce(f"agent: {outcome.result} {outcome.batch_id} ({outcome.note})")

            scheduler.add_job(tick, "interval", seconds=max(30.0, settings.poll_seconds * 15))
            scheduler.start()
        try:
            passes = 0
            while not stop.is_set():
                for path in files.poll():
                    if stop.is_set():  # a soft kill stops between files, not after the whole batch of them
                        break
                    outcome = await agent.process_file(path)
                    announce(f"agent: {outcome.result:9} {outcome.batch_id} {outcome.note}".rstrip())
                for path in notices.poll():
                    if stop.is_set():
                        break
                    await agent.process_notice(path)
                passes += 1
                if once and passes >= 2:
                    break
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(settings.poll_seconds):
                        await stop.wait()
        finally:
            if scheduler.running:
                scheduler.shutdown(wait=False)
            if not KILL_LATCH.is_set():  # after a kill the supervisor closes these, after the acknowledgment
                await agent.llm.aclose()
                agent.close()
