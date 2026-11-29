"""The agent's side of the kill switch (CLAUDE.md section 12, "Kill switch: implementation rules").

Two parts:

    KillListener   a dedicated connection that is NOT part of any pool, opened with autocommit=True because notifications
                   are never delivered inside an open transaction. It runs LISTEN and then IMMEDIATELY reads
                   control.kill_signals (a NOTIFY sent before LISTEN registered is lost for good), and wakes at least every
                   NS_KILL_POLL_SECONDS (5) to read the table again, so a lost notification costs at most that long. TCP
                   keepalives notice a dead connection in about 25 seconds. If the connection drops it reconnects,
                   re-LISTENs and re-reads. Whether the system is killed is decided by the NEWEST signal row.
    supervise      owns the listener and ONE root task. On a hard kill it runs this sequence, in this order:
                       1. write nothing yet, set the irreversible latch (nothing new may start)
                       2. close the sync data connection, so nothing can keep working or reconnect
                       3. cancel the root task, exactly once (repeated cancels leak and can turn into OperationalError)
                       4. let it unwind for at most NS_KILL_DRAIN_SECONDS (3): a streaming model call is closed in its
                          `finally`, planned steps are traced as `stopped`
                       5. only then acknowledge to the control plane (`kill_ack` in the trace), close the model client
                          (closing it earlier raises errors for requests still in flight) and the trace connection
                       6. if the root task is STILL not done, exit the process (os._exit(1) by default)

Rules this module follows: no asyncio.shield, no to_thread or executors, no return/break/continue in finally, no bare
except and no `except BaseException`, a supervisor that cancels a child never swallows its own cancellation, and an
OperationalError raised while the latch is set is a kill, not something to retry.

Limit, stated plainly: the agent's database calls are synchronous psycopg inside async code. While one runs the event loop
is blocked, so the listener cannot run and a kill waits for the call to return. The revoke layer is the backstop for
exactly that: it terminates the session and the statement is aborted by the server.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg import sql

from nightshift.config import Settings
from nightshift.llm.budget import KILL_LATCH, KillLatch

CHANNEL = "nightshift_kill"
RECONNECT_SECONDS = 0.25
EXIT_KILLED = 4
"""The exit status of an agent stopped by the kill switch (3 is taken: not implemented)."""


class AgentKilled(RuntimeError):
    """The agent was stopped by the kill switch."""


@dataclass(frozen=True)
class KillSignal:
    id: int
    kind: str
    layers: tuple[str, ...]

    @property
    def hard(self) -> bool:
        return "hard" in self.layers or "revoke" in self.layers


@dataclass
class KillHooks:
    """What the supervisor may close and say. `run_agent` fills these in once its connections exist."""

    close_data: Callable[[], None] = lambda: None
    close_client: Callable[[], Awaitable[None]] | None = None
    close_trace: Callable[[], None] = lambda: None
    acknowledge: Callable[[int], None] = lambda signal_id: None


def _signal_from(row: tuple[Any, ...]) -> KillSignal:
    payload = row[2] if isinstance(row[2], dict) else {}
    layers = tuple(str(x) for x in payload.get("layers", ["soft", "hard", "revoke"]))
    return KillSignal(int(row[0]), str(row[1]), layers)


def assert_not_killed(settings: Settings) -> None:
    """Refuse to start while the newest signal is a kill. After a kill, a human runs `unkill` first."""
    try:
        with psycopg.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True) as connection:
            row = connection.execute(
                "SELECT id, kind, payload FROM control.kill_signals ORDER BY id DESC LIMIT 1"
            ).fetchone()
    except psycopg.OperationalError as error:
        raise AgentKilled(f"the agent cannot log in ({type(error).__name__}): is the kill switch in force?") from error
    if row and str(row[1]) == "kill":
        raise AgentKilled("the newest kill signal is still in force: run `python -m nightshift unkill --reason ...`")


class KillListener:
    def __init__(
        self,
        settings: Settings,
        on_signal: Callable[[KillSignal], None],
        *,
        poll_seconds: float | None = None,
    ) -> None:
        self.settings = settings
        self.on_signal = on_signal
        self.poll = poll_seconds if poll_seconds is not None else settings.kill_poll_seconds
        self.connections = 0
        """How many times the dedicated connection was opened (a test reads this to see the reconnect path run)."""
        self._seen = 0

    async def _check(self, connection: psycopg.AsyncConnection) -> None:
        cursor = await connection.execute("SELECT id, kind, payload FROM control.kill_signals ORDER BY id DESC LIMIT 1")
        row = await cursor.fetchone()
        if row and str(row[1]) == "kill" and int(row[0]) > self._seen:
            self._seen = int(row[0])
            self.on_signal(_signal_from(row))

    async def run(self, stop: asyncio.Event) -> None:
        """Listen until `stop` is set. Reconnects when the connection is lost."""
        refused_after_connecting = False
        while not stop.is_set():
            try:
                connection = await psycopg.AsyncConnection.connect(
                    self.settings.db.conninfo(),
                    autocommit=True,
                    connect_timeout=5,
                    keepalives=1,
                    keepalives_idle=10,
                    keepalives_interval=5,
                    keepalives_count=3,
                )
            except psycopg.OperationalError as error:
                if self.connections and "not permitted to log in" in str(error):
                    # The role was revoked. That IS a kill, whether or not a signal row can still be read.
                    if not refused_after_connecting:
                        refused_after_connecting = True
                        self.on_signal(KillSignal(self._seen, "kill", ("revoke",)))
                await asyncio.sleep(RECONNECT_SECONDS)
                continue
            self.connections += 1
            try:
                async with connection:
                    await connection.execute(sql.SQL("LISTEN {}").format(sql.Identifier(CHANNEL)))
                    await self._check(connection)  # a notification sent before LISTEN is lost: read the table now
                    while not stop.is_set():
                        async for _notice in connection.notifies(timeout=self.poll, stop_after=1):
                            break
                        await self._check(connection)
            except psycopg.OperationalError:
                await asyncio.sleep(RECONNECT_SECONDS)  # lost the connection: reconnect, re-LISTEN and re-read


async def supervise(
    settings: Settings,
    root: Coroutine[Any, Any, None],
    hooks: KillHooks,
    *,
    soft_stop: asyncio.Event | None = None,
    latch: KillLatch = KILL_LATCH,
    exit_fn: Callable[[int], None] = os._exit,
    drain_seconds: float | None = None,
    poll_seconds: float | None = None,
    announce: Callable[[str], None] = print,
    listener_out: list[KillListener] | None = None,
) -> None:
    """Run `root` under the kill switch. Returns when it finishes; raises AgentKilled after a hard kill."""
    assert_not_killed(settings)
    drain = settings.kill_drain_seconds if drain_seconds is None else drain_seconds
    killed = asyncio.Event()
    received: list[KillSignal] = []

    def on_signal(signal: KillSignal) -> None:
        if signal.hard:
            received.append(signal)
            killed.set()
        elif soft_stop is not None:
            soft_stop.set()  # finish the current step, then stop

    listener = KillListener(settings, on_signal, poll_seconds=poll_seconds)
    if listener_out is not None:
        listener_out.append(listener)
    stop_listener = asyncio.Event()
    listener_task = asyncio.create_task(listener.run(stop_listener))
    root_task = asyncio.create_task(root)
    kill_wait = asyncio.create_task(killed.wait())
    try:
        await asyncio.wait({root_task, kill_wait}, return_when=asyncio.FIRST_COMPLETED)
        if not killed.is_set():
            kill_wait.cancel()
            root_task.result()  # a crash in the work propagates
            return
        announce("agent: KILL received, stopping")
        await _hard_stop(root_task, hooks, latch, drain, exit_fn, received[0])
        raise AgentKilled(f"stopped by the kill switch (signal {received[0].id})")
    finally:
        stop_listener.set()
        listener_task.cancel()
        kill_wait.cancel()


async def _hard_stop(
    root_task: asyncio.Task[None],
    hooks: KillHooks,
    latch: KillLatch,
    drain: float,
    exit_fn: Callable[[int], None],
    signal: KillSignal,
) -> None:
    latch.set()  # 1. irreversible: nothing new starts, every retry loop sees it at the top of its attempt
    try:
        hooks.close_data()  # 2. the data connection: nothing keeps working or reconnects
    except psycopg.Error:
        pass  # closing a connection the server already dropped must not stop the sequence
    root_task.cancel()  # 3. exactly once
    await asyncio.wait({root_task}, timeout=drain)  # 4. bounded unwind (a streaming call closes in its `finally`)
    stuck = not root_task.done()
    if not stuck:
        try:
            hooks.acknowledge(signal.id)  # 5. only now: the stopped events are written
        except (psycopg.Error, RuntimeError):
            pass  # the trace connection may already be gone; the control plane then terminates after its grace
    if hooks.close_client is not None:
        await hooks.close_client()  # only after the work has unwound
    try:
        hooks.close_trace()
    except (psycopg.Error, RuntimeError, OSError):
        pass
    if stuck:
        exit_fn(1)  # 6. nothing else can stop it
