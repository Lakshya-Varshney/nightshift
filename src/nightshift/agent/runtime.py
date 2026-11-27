"""The agent service's process loop.

Scaffold: it proves the agent's credentials work and reports a heartbeat. Triggers, the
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
    connection = await psycopg.AsyncConnection.connect(
        settings.db.conninfo(), connect_timeout=5, autocommit=True
    )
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


async def run_idle(settings: Settings, heartbeat: Path = HEARTBEAT_PATH) -> None:
    """Beat until cancelled. A login that keeps failing means the role was revoked: stop."""
    failures = 0
    announced = False
    while True:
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
    task = asyncio.current_task()
    if task is not None and sys.platform != "win32":
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    await run_idle(settings)


def main() -> int:
    settings = Settings.from_env()
    try:
        asyncio.run(_main(settings))
    except (asyncio.CancelledError, KeyboardInterrupt):
        print("agent: stopped")
    return 0
