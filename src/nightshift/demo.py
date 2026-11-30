"""`python -m nightshift demo`: one unattended incident, from a broken file arriving to a verified result.

It resets the sandbox, starts the REAL agent process (`python -m nightshift agent`, the same code the container runs) in its own
folders with a short soak, and then lets a schedule, not a typed command, deliver a broken batch a few seconds later. Nothing in
the agent knows it is a demo. The demo then checks the trace it produced: the hash chain, a replay with no model call, and that no
model request went unrecorded (so the run really was mock mode, $0).

`--kill` presses the kill switch while the agent is inside its soak window, shows what the three layers did, then resumes with a
reason. That run is the one a recording of the kill switch should show.
"""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler

from nightshift.chaos.generator import inject
from nightshift.config import Settings
from nightshift.control import killswitch
from nightshift.control.replay import replay_file
from nightshift.control.trace import read_file_events, verify_file
from nightshift.pipeline.seed import seed
from nightshift.report.incident_report import build_report

SCENARIO = "uncontracted_rename"
"""A drifted column: the model diagnoses it, plans one repair and the verifier publishes. Its default hour matches the recordings."""
OWN_TRAPS = Path(__file__).resolve().parents[2] / "traps" / "nightshift"
OUTCOME = re.compile(r"^agent:\s+(published|escalated|stopped|skipped)\s+(\S+)")
TRACE_RUN = re.compile(r"trace run (run-[0-9TZ]+-[0-9a-f]+)")


@dataclass
class DemoResult:
    ok: bool
    outcome: str = ""
    batch: str = ""
    run_id: str = ""
    trace: Path | None = None
    seconds: float = 0.0
    model_calls: int = 0
    unrecorded: int = 0
    killed: bool = False
    report: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)


def agent_environment(role: Settings, dirs: dict[str, Path], soak: float) -> dict[str, str]:
    """What `python -m nightshift agent` reads, for the agent role, with the demo's own folders. No model key: mock mode."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("NS_")}
    env.update(
        NS_DB_HOST=role.db.host, NS_DB_PORT=str(role.db.port), NS_DB_NAME=role.db.name, NS_DB_USER=role.db.user,
        NS_DB_PASSWORD=role.db.password, NS_LLM_MODE="mock", NS_SOAK_SECONDS=str(soak), NS_POLL_SECONDS="0.5",
        NS_LANDING_DIR=str(dirs["landing"]), NS_NOTICES_DIR=str(dirs["notices"]), NS_OUTBOX_DIR=str(dirs["outbox"]),
        NS_TRACES_DIR=str(dirs["traces"]), NS_KILL_POLL_SECONDS="1", PYTHONUNBUFFERED="1",
    )  # fmt: skip
    return env


def _pump(stream, sink: queue.Queue[str]) -> None:  # noqa: ANN001
    for line in iter(stream.readline, ""):
        sink.put(line.rstrip("\n"))


def run_demo(
    delay: float = 20.0,
    soak: float = 1.0,
    kill: bool = False,
    announce: Callable[[str], None] = print,
    keep: Path | None = None,
    hold: float = 0.0,
) -> DemoResult:
    """Run one incident through the real agent process. With `kill`, press the kill switch during the soak window."""
    started = time.monotonic()
    result = DemoResult(ok=False)
    admin = Settings.for_host("admin")
    agent_role = Settings.for_host("agent")
    control = Settings.for_host("control")
    work = Path(tempfile.mkdtemp(prefix="nightshift-demo-"))
    dirs = {name: work / name for name in ("landing", "notices", "outbox", "traces")}
    for folder in dirs.values():
        folder.mkdir(parents=True)
    import psycopg

    announce("demo: resetting the sandbox (14 days of clean synthetic history)")
    with psycopg.connect(admin.db.conninfo(), connect_timeout=5, autocommit=True) as connection:
        seed(connection, work / "seed_traces")

    announce(f"demo: starting the agent (the real `python -m nightshift agent`, mock mode, soak {soak:g} s)")
    process = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "nightshift", "agent"], env=agent_environment(agent_role, dirs, soak),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )  # fmt: skip
    lines: queue.Queue[str] = queue.Queue()
    threading.Thread(target=_pump, args=(process.stdout, lines), daemon=True).start()
    scheduler = BackgroundScheduler()

    def next_line(timeout: float) -> str | None:
        try:
            line = lines.get(timeout=timeout)
        except queue.Empty:
            return None
        result.lines.append(line)
        announce("  " + line)
        return line

    try:
        deadline = time.monotonic() + 60
        while not result.run_id and time.monotonic() < deadline:
            line = next_line(1.0)
            if line and (match := TRACE_RUN.search(line)):
                result.run_id = match.group(1)
        if not result.run_id:
            result.problems.append("the agent did not report that it was watching within 60 seconds")
            return result
        trace_path = dirs["traces"] / f"{result.run_id}.jsonl"

        def deliver() -> None:  # the schedule, not a typed command
            done = inject(
                SCENARIO, landing_dir=dirs["landing"], notices_dir=dirs["notices"], ground_truth_dir=work / "truth",
                traps_dir=OWN_TRAPS,
            )  # fmt: skip
            announce(f"schedule: a broken batch arrived ({done.landing_files[0].name}); nobody typed anything")

        scheduler.start()
        scheduler.add_job(deliver, "date", run_date=datetime.now(UTC) + timedelta(seconds=delay))
        announce(f"demo: the schedule will deliver a broken batch in {delay:g} s; watch the agent handle it alone")

        deadline = time.monotonic() + delay + 180
        pressed = False
        while time.monotonic() < deadline:
            if kill and not pressed and trace_path.is_file() and '"tool":"verify_batch"' in _read(trace_path):
                announce("demo: the agent is inside its soak window; pressing the kill switch (all three layers)")
                report = killswitch.kill(control, reason="demo: kill during the soak window", by="demo")
                pressed, result.killed = True, True
                announce(f"demo: kill {'ok' if report.ok else 'FAILED'}: layers {list(report.layers)}, "
                         f"agent acknowledged {report.acknowledged}, sessions left {report.sessions_left}")  # fmt: skip
                try:
                    process.wait(30)
                except subprocess.TimeoutExpired:
                    result.problems.append("the agent process was still running 30 s after the kill")
                break
            line = next_line(0.3)
            if line and (match := OUTCOME.match(line)):
                result.outcome, result.batch = match.group(1), match.group(2)
                break
            if process.poll() is not None and not result.killed:
                result.problems.append(f"the agent exited early with status {process.returncode}")
                break
        else:
            result.problems.append("no outcome within the time limit")
        if kill and result.killed:
            if hold > 0:  # long enough for the dashboard to show the kill switch in force
                announce(f"demo: the kill switch stays in force for {hold:g} s")
                time.sleep(hold)
            killswitch.unkill(control, reason="demo over: the soak was interrupted on purpose", by="demo")
            announce("demo: unkill with a reason (traced); the agent role can log in again")
        result.trace = trace_path if trace_path.is_file() else None
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()

    _check(result, kill)
    result.seconds = time.monotonic() - started
    if keep is not None and result.trace is not None:
        keep.mkdir(parents=True, exist_ok=True)
        (keep / result.trace.name).write_bytes(result.trace.read_bytes())
    return result


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _check(result: DemoResult, kill: bool) -> None:
    """What the demo promises about its own trace: valid chain, replayable with no model call, nothing unrecorded."""
    if result.trace is None:
        result.problems.append("no trace file was written")
        return
    verified = verify_file(result.trace)
    if not verified.ok:
        result.problems.append(f"verify-trace: {verified.summary()}")
    replayed = replay_file(result.trace)
    if not replayed.chain_ok or replayed.differences:
        result.problems.append("replay found a difference")
    events = read_file_events(result.trace)[0]
    calls = [e for e in events if e.tool == "chat_completion"]
    result.model_calls = len(calls)
    result.unrecorded = sum(e.outcome == "skipped" for e in calls)
    if result.unrecorded:
        result.problems.append(f"{result.unrecorded} model call(s) had no recording")
    if kill:
        stopped = [e for e in events if e.outcome == "stopped"]
        if not stopped:
            result.problems.append("the kill left no `stopped` event in the trace")
    else:
        incident = next((e.incident_id for e in events if e.incident_id), None)
        if incident is None:
            result.problems.append("the broken batch opened no incident")
        else:
            batch = next((e.args.get("batch_id") for e in events if e.args.get("batch_id")), None)
            report = build_report(events, incident, batch)
            result.report = [s.render() for s in report.sentences()]
        if result.outcome != "published":
            result.problems.append(f"expected the repair to be published, got {result.outcome or 'nothing'}")
    result.ok = not result.problems
