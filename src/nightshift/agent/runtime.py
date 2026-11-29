"""The agent service's process loop.

The service: a heartbeat for the container health check, and the agent loop (agent/loop.py). The
diagnoser and the executor arrive in later phases and plug into this loop.
"""

from __future__ import annotations

import asyncio
import signal
import sys
import time
from pathlib import Path

import psycopg

from nightshift.config import HEARTBEAT_PATH, Settings

BEAT_SECONDS = 5.0
MAX_CONSECUTIVE_FAILURES = 3


async def ping_database(settings: Settings) -> str:
    """Log in as the agent's role and return the role the server sees."""
    connection = await psycopg.AsyncConnection.connect(settings.db.conninfo(), connect_timeout=5, autocommit=True)
    async with connection:
        cursor = await connection.execute("SELECT current_user")
        row = await cursor.fetchone()
    return str(row[0]) if row else ""


def write_heartbeat(path: Path) -> None:
    path.write_text(str(time.time()), encoding="utf-8")


def heartbeat_age(path: Path) -> float | None:
    """Seconds since the last heartbeat, or None if there has not been one."""
    try:
        return time.time() - float(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


async def run_idle(settings: Settings, heartbeat: Path = HEARTBEAT_PATH, stop: asyncio.Event | None = None) -> None:
    """Beat until cancelled or `stop` is set (a soft kill: a stopped loop must not keep a healthy heartbeat going).
    A login that keeps failing means the role was revoked: stop."""
    failures = 0
    announced = False
    while stop is None or not stop.is_set():
        try:
            role = await ping_database(settings)
        except psycopg.OperationalError as error:
            failures += 1
            print(f"agent: database login failed ({failures}/{MAX_CONSECUTIVE_FAILURES}): {error}", file=sys.stderr)
            if failures >= MAX_CONSECUTIVE_FAILURES:
                print("agent: login keeps failing, stopping", file=sys.stderr)
                raise SystemExit(1) from error
        else:
            if failures:
                print("agent: database login recovered", file=sys.stderr)
            if not announced:
                print(f"agent: up as {role}, mode={settings.llm_mode}")
                announced = True
            failures = 0
            write_heartbeat(heartbeat)
        await asyncio.sleep(BEAT_SECONDS)


async def _main(settings: Settings) -> None:
    """The agent service: the heartbeat (the container health check reads it) and the agent loop, side by side.

    One TaskGroup, so if either task dies the other is cancelled with it: a loop that stopped must not
    leave a heartbeat saying everything is fine."""
    from nightshift.agent.kill import KillHooks, supervise
    from nightshift.agent.loop import run_agent

    task = asyncio.current_task()
    if task is not None and sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    stop = asyncio.Event()
    hooks = KillHooks()

    async def serve() -> None:
        async with asyncio.TaskGroup() as group:  # the root TaskGroup the kill switch cancels, once
            group.create_task(run_idle(settings, stop=stop))
            group.create_task(run_agent(settings, stop, hooks=hooks))

    await supervise(settings, serve(), hooks, soft_stop=stop)


def main() -> int:
    settings = Settings.from_env()
    from nightshift.agent.kill import EXIT_KILLED, AgentKilled

    try:
        asyncio.run(_main(settings))
    except AgentKilled as error:
        print(f"agent: {error}", file=sys.stderr)
        return EXIT_KILLED
    except (asyncio.CancelledError, KeyboardInterrupt):
        print("agent: stopped")
    return 0
