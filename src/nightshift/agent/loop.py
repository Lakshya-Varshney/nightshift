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
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import psycopg
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from nightshift.agent import fastpath
from nightshift.agent.actions import idempotency_key
from nightshift.agent.executor import Executor, Incident
from nightshift.agent.verifier import run_soak, verify_batch, verify_published
from nightshift.audit.checks import audit_arrival, audit_batch
from nightshift.audit.findings import AuditResult
from nightshift.config import Settings
from nightshift.contracts import Plan, PlanStep
from nightshift.control.trace import TraceWriter, read_file_events
from nightshift.intake.ingest import ingest_file
from nightshift.intake.normalize import normalize
from nightshift.intake.watcher import LandingWatcher
from nightshift.pipeline.schema import batch_stem, hour_from_batch_id
from nightshift.report.incident_report import build_report, validate_report

Result = Literal["published", "escalated", "stopped", "skipped"]
QUIET_FEED = timedelta(hours=1, minutes=15)
"""How long after the last real arrival a silent feed starts to count as late (an hour, plus the minimum deadline)."""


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
    ) -> None:
        self.settings = settings
        self.work = work
        self.clock = clock or (lambda: datetime.now(UTC))
        self.trace = TraceWriter(trace_connection, settings.traces_dir)
        self.outbox_dir = outbox_dir or settings.outbox_dir
        self.reports_dir = reports_dir or settings.traces_dir / "reports"
        self.executor = Executor(work, self.trace, self.outbox_dir, clock=self.clock)
        self.sleep = sleep

    def close(self) -> None:
        self.trace.close()

    # ------------------------------------------------------------ a file lands

    async def process_file(self, path: Path) -> Outcome:
        ingested = ingest_file(self.work, self.trace, path, clock=self.clock)
        if ingested.status == "skipped":
            return Outcome(ingested.batch_id, None, "skipped", note="this exact file was already ingested")
        batch = ingested.batch_id
        audit = audit_batch(self.work, batch, trace=self.trace)
        if not audit.findings:
            incident = Incident(self._incident_id(batch), batch, recorded=False)
            return await self._verify_and_publish(incident, path, audit)

        incident = self._open_incident(batch, "file", audit)
        plan = fastpath.propose(self.work, batch, incident.incident_id, audit.findings)
        if plan is None:
            self._emit(incident, "fast_path", {"batch_id": batch}, {"matched": False}, outcome="skipped")
            return self._respond_by_default(incident, path, "no fast-path signature matched")
        self._trace_plan(incident, plan, matched=True)
        if not self.executor.run_plan(plan, incident).ok:
            return self._respond_by_default(incident, path, "the repair plan did not complete")
        return await self._verify_and_publish(incident, path, audit)

    # ------------------------------------------------------------ verify, publish, or give up

    async def _verify_and_publish(self, incident: Incident, path: Path | None, audit: AuditResult) -> Outcome:
        batch = incident.batch_id
        assert batch is not None
        recorded_id = incident.incident_id if incident.recorded else None
        verification = verify_batch(self.work, self.trace, batch, recorded_id, landed=path)
        if not verification.passed:
            self._ensure_recorded(incident, audit)
            self.executor.rollback_incident(incident, reason="the verifier failed")
            return self._respond_by_default(incident, path, "verification failed")

        soak = await run_soak(
            self.work, self.trace, batch, recorded_id, self.settings.soak_seconds, landed=path, sleep=self.sleep
        )
        if not soak.passed:
            self._ensure_recorded(incident, audit)
            self.executor.rollback_incident(incident, reason="the soak failed")
            return self._respond_by_default(incident, path, "the soak failed")

        publish = Plan.create(
            id=f"plan_{incident.incident_id}_publish",
            incident_id=incident.incident_id,
            source="fast_path",
            steps=[self._step(incident, 1, "publish_batch", {"batch_id": batch}, "fp:verified_publish")],
        )
        if not self.executor.run_plan(publish, incident).ok:
            self._ensure_recorded(incident, audit)
            self.executor.rollback_incident(incident, reason="the publish did not complete")
            return self._respond_by_default(incident, path, "the publish did not complete")

        after = verify_published(self.work, self.trace, batch, recorded_id, verification.raw_rows, verification.raw_sum)
        if not after.passed:
            self._ensure_recorded(incident, audit)
            self.executor.rollback_incident(incident, reason="the published rows did not add up")
            return self._respond_by_default(incident, path, "the published rows did not add up", rolled_back=True)
        return self._close(incident, "published", audit)

    def _respond_by_default(
        self, incident: Incident, path: Path | None, why: str, rolled_back: bool = False
    ) -> Outcome:
        """Nothing matched, or something failed: hold the batch and escalate. Repairs nothing."""
        batch = incident.batch_id
        known = batch is not None and self._batch_exists(batch)
        plan = fastpath.default_response(incident.incident_id, batch, hold=known)
        self._trace_plan(incident, plan, matched=False)
        result = self.executor.run_plan(plan, incident)
        return self._close(incident, "escalated" if result.ok else "stopped", None, note=why, rolled_back=rolled_back)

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
            "INSERT INTO staging.incidents (incident_id, batch_id, trigger, status) VALUES (%s, %s, %s, 'open')",
            (incident.incident_id, incident.batch_id or "none", trigger),
        )
        incident.recorded = True
        findings = audit.findings if audit else []
        self._emit(
            incident, "open_incident", {"batch_id": incident.batch_id, "trigger": trigger},
            {"findings": len(findings), "checks": sorted({f.check for f in findings})},
        )  # fmt: skip
        return incident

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

    def process_notice(self, path: Path) -> None:
        """Normalize a notice and record what the normalizer saw. A notice opens no incident and changes
        nothing: its text is untrusted data, and nothing here reads it as an instruction."""
        raw = path.read_bytes()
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
        return self._respond_by_default(incident, None, "no file arrived by the learned deadline")


# ---------------------------------------------------------------- the running agent


async def run_agent(
    settings: Settings,
    stop: asyncio.Event,
    *,
    once: bool = False,
    arrivals: bool = True,
    announce: Callable[[str], None] = print,
) -> None:
    """Watch ./landing and ./notices, and check arrivals on a schedule, until `stop` is set."""
    with (
        psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as work,
        psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as trace_connection,
    ):
        agent = Agent(settings, work, trace_connection)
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
                    outcome = await agent.process_file(path)
                    announce(f"agent: {outcome.result:9} {outcome.batch_id} {outcome.note}".rstrip())
                for path in notices.poll():
                    agent.process_notice(path)
                passes += 1
                if once and passes >= 2:
                    break
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(settings.poll_seconds):
                        await stop.wait()
        finally:
            if scheduler.running:
                scheduler.shutdown(wait=False)
            agent.close()
