"""The control plane's side of the kill switch (CLAUDE.md section 12, "Kill switch: implementation rules").

One action stops everything. It has three layers, and a kill runs all three unless asked otherwise:

    soft     set the kill flag. The gate refuses every further step (R1) and the agent loop finishes the current step,
             then stops
    hard     tell the agent right now: a durable row in control.kill_signals plus NOTIFY, in ONE transaction, so the
             notification fires only on commit. The agent's listener cancels the in-flight work (a streaming model
             call is closed, planned steps are traced as `stopped`)
    revoke   ALTER ROLE ns_agent NOLOGIN, then terminate every ns_agent session and sweep until none is left. This works
             even if the agent process ignores flags, signals and cancellation

The order of the revoke layer is the point of this module, and each step exists because the one before it is not enough:

    1. persist and broadcast, in one transaction (a NOTIFY alone is lost if nobody is listening)
    2. commit NOLOGIN BEFORE terminating anything. Otherwise the agent's connection code reconnects in the gap, and a
       session that connects before the revoke survives it: Postgres checks login only when a connection starts
    3. wait a short, bounded grace for the agent's own acknowledgment (`kill_ack` in the trace). The agent writes its
       `stopped` events through its own connections, and once those are terminated it cannot write anything. A rogue
       process never acknowledges, so the grace is simply spent and the sessions are terminated anyway
    4. pg_terminate_backend(pid, 5000) on every ns_agent client backend, then run the SAME query again until it returns
       no row: a session that was starting during the first scan is not listed yet. The agent is confirmed gone from the
       final empty query, never from the function's return value

Never pg_cancel_backend (it does nothing to a session that is idle in a transaction, which is exactly an agent waiting on
a model call with a transaction open), never kill -9 a Postgres process, never DROP ROLE before the sweep.

Everything here is plain synchronous psycopg run as ns_control, which has no LLM key. The dashboard calls it from a worker
thread; the CLI calls it directly.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql

from nightshift.config import Settings
from nightshift.control.trace import TraceWriter

CHANNEL = "nightshift_kill"
AGENT_ROLE = "ns_agent"
ALL_LAYERS = ("soft", "hard", "revoke")
SWEEP_DEADLINE_SECONDS = 15.0


@dataclass(frozen=True)
class Signal:
    id: int
    kind: str  # kill or unkill
    issued_by: str
    reason: str
    payload: dict[str, Any]


@dataclass
class KillReport:
    signal_id: int | None = None
    layers: tuple[str, ...] = ()
    phases: list[tuple[str, float]] = field(default_factory=list)
    """(phase name, seconds since the kill started), in the order they happened."""
    acknowledged: bool = False
    terminated: int = 0
    sweeps: int = 0
    sessions_left: int = 0

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.phases]

    @property
    def ok(self) -> bool:
        return self.sessions_left == 0 if "revoke" in self.layers else True


def latest_signal(connection: psycopg.Connection) -> Signal | None:
    """The newest row of control.kill_signals. Whether the system is killed is decided by THIS row's kind: old kill rows
    followed by an unkill must not read as killed."""
    row = connection.execute(
        "SELECT id, kind, issued_by, reason, payload FROM control.kill_signals ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return Signal(int(row[0]), str(row[1]), str(row[2]), str(row[3]), dict(row[4])) if row else None


def is_killed(connection: psycopg.Connection) -> bool:
    signal = latest_signal(connection)
    return signal is not None and signal.kind == "kill"


def agent_sessions(connection: psycopg.Connection) -> list[int]:
    """pids of every ns_agent client backend. Needs pg_read_all_stats: without it Postgres hides backend_type for
    other roles' sessions, the query matches nothing, and a sweep would report the agent gone while it is not."""
    rows = connection.execute(
        "SELECT pid FROM pg_stat_activity WHERE usename = %s AND backend_type = 'client backend' AND pid <> pg_backend_pid()",
        (AGENT_ROLE,),
    ).fetchall()
    return [int(r[0]) for r in rows]


def _connect(settings: Settings) -> psycopg.Connection:
    return psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True)


def _wait_for_ack(connection: psycopg.Connection, signal_id: int, grace: float, sleep: Callable[[float], None]) -> bool:
    """True if the agent wrote a `kill_ack` trace event for THIS signal within `grace` seconds. Matched by signal id,
    never by timestamp: the agent, the control plane and the database may be on three different clocks."""
    deadline = time.monotonic() + grace
    while True:
        row = connection.execute(
            "SELECT 1 FROM control.trace WHERE tool = 'kill_ack' AND (args ->> 'signal_id')::bigint = %s LIMIT 1",
            (signal_id,),
        ).fetchone()
        if row:
            return True
        if time.monotonic() >= deadline:
            return False
        sleep(0.05)


def kill(
    settings: Settings,
    *,
    reason: str,
    by: str,
    layers: tuple[str, ...] = ALL_LAYERS,
    on_phase: Callable[[str], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> KillReport:
    """Stop everything. Returns what happened, in order. Raises nothing for an agent that is already gone."""
    unknown = set(layers) - set(ALL_LAYERS)
    if unknown or not layers:
        raise ValueError(f"layers must be a non-empty subset of {ALL_LAYERS}")
    report = KillReport(layers=tuple(layers))
    started = time.monotonic()

    def phase(name: str) -> None:
        report.phases.append((name, round(time.monotonic() - started, 3)))
        if on_phase is not None:
            on_phase(name)

    with _connect(settings) as connection:
        # 1. persist and broadcast: one transaction, so the notification fires only on commit
        with connection.transaction():
            row = connection.execute(
                "INSERT INTO control.kill_signals (kind, issued_by, reason, payload) VALUES ('kill', %s, %s, %s::jsonb)"
                " RETURNING id",
                (by, reason[:200], json.dumps({"layers": list(layers)})),
            ).fetchone()
            assert row is not None
            report.signal_id = int(row[0])
            connection.execute(
                "UPDATE control.flags SET value = 'on', reason = %s, set_by = %s, set_at = now() WHERE name = 'kill_switch'",
                (reason[:200], by),
            )
            if "hard" in layers or "soft" in layers:
                connection.execute(
                    "SELECT pg_notify(%s, %s)", (CHANNEL, json.dumps({"id": report.signal_id, "layers": list(layers)}))
                )
        phase("persist")
        if "revoke" in layers:
            # 2. revoke login BEFORE terminating anything, in its own committed statement
            connection.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(AGENT_ROLE)))
            phase("revoke")
            # 3. a short, bounded grace for the agent's own acknowledgment; a rogue process never gives one
            report.acknowledged = _wait_for_ack(connection, report.signal_id, settings.kill_ack_grace_seconds, sleep)
            phase("acknowledged" if report.acknowledged else "grace_spent")
            # 4. terminate, then sweep until the same query finds nothing
            deadline = time.monotonic() + SWEEP_DEADLINE_SECONDS
            while True:
                pids = agent_sessions(connection)
                report.sweeps += 1
                if not pids:
                    break
                for pid in pids:
                    connection.execute("SELECT pg_terminate_backend(%s, 5000)", (pid,))
                    report.terminated += 1
                if time.monotonic() > deadline:
                    report.sessions_left = len(agent_sessions(connection))
                    phase("sweep_timed_out")
                    break
                sleep(0.02)
            phase("sweep_empty" if report.sessions_left == 0 else "sweep_failed")
        _trace(
            settings, connection, "kill", f"a kill was requested by {by}", f"layers {','.join(layers)}",
            {"signal_id": report.signal_id, "layers": list(layers), "reason": reason[:200]},
            {"phases": report.phases, "terminated": report.terminated, "sweeps": report.sweeps,
             "sessions_left": report.sessions_left, "agent_acknowledged": report.acknowledged},
            "ok" if report.ok else "error",
        )  # fmt: skip
    return report


def unkill(settings: Settings, *, reason: str, by: str) -> Signal:
    """Resume after a kill. A reason is required and the act is traced. It does NOT restart the agent process: a closed
    connection cannot be reopened and the latch is irreversible, so the agent must be started again (restart_agent)."""
    if not reason.strip():
        raise ValueError("unkill needs a reason: a person is deciding the system may run again")
    with _connect(settings) as connection:
        with connection.transaction():
            row = connection.execute(
                "INSERT INTO control.kill_signals (kind, issued_by, reason) VALUES ('unkill', %s, %s) RETURNING id",
                (by, reason[:200]),
            ).fetchone()
            assert row is not None
            connection.execute(
                "UPDATE control.flags SET value = 'off', reason = %s, set_by = %s, set_at = now() WHERE name = 'kill_switch'",
                (reason[:200], by),
            )
        connection.execute(sql.SQL("ALTER ROLE {} LOGIN").format(sql.Identifier(AGENT_ROLE)))
        signal = latest_signal(connection)
        assert signal is not None
        _trace(
            settings, connection, "unkill", f"{by} asked to resume", "the agent may log in again; it must be restarted",
            {"signal_id": signal.id, "reason": reason[:200]}, {"agent_login": "restored"}, "ok",
        )  # fmt: skip
    return signal


def restart_agent(project_dir: Path | None = None) -> tuple[bool, str]:
    """Best effort: `docker compose restart agent`. Returns (restarted, what to do otherwise)."""
    docker = shutil.which("docker")
    if docker is None:
        return False, "start the agent again yourself (python -m nightshift run, or docker compose up -d agent)"
    try:
        done = subprocess.run(  # noqa: S603  (fixed argument list, no shell, no user input)
            [docker, "compose", "restart", "agent"],
            cwd=project_dir,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"docker compose restart agent did not run ({type(error).__name__}); start the agent yourself"
    if done.returncode != 0:
        return False, "docker compose restart agent failed (no compose service here?); start the agent yourself"
    return True, "the agent container was restarted"


def _trace(
    settings: Settings, connection: psycopg.Connection, tool: str, saw: str, decided: str,
    args: dict[str, Any], result: dict[str, Any], outcome: str,
) -> None:  # fmt: skip
    with TraceWriter(connection, settings.traces_dir) as trace:
        trace.append(
            actor="control",
            saw=saw,
            decided=decided,
            tool=tool,
            args=args,
            result=result,
            outcome=outcome,  # type: ignore[arg-type]
        )


def now_utc() -> datetime:
    return datetime.now(UTC)
