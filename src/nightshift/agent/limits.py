"""Budgets, rate caps and the circuit breaker (gate rule R6, CLAUDE.md sections 9 and 12).

The gate stays a pure function: this module reads the numbers it needs from the database and hands them over in the
PolicyState. Nothing here can be raised by a notice, a claim or a model: the limits are `Settings` values (environment,
set by humans) and the breaker's reset is a row in `control.flags`, which the agent role can read and cannot write.

What R6 caps (`CAPPED`): the repair actions that change data in staging, plus the backfill. What it never caps:

    * the safe exits (hold the batch, escalate, mark stale, request redelivery, notify the owner), so the agent can
      always stop safely, however many repairs it has made or failed today;
    * the publish of a verified batch. A publish is gated by the verifier, the soak and the database itself, and a
      daily count of routine hourly batches would stop a healthy feed.

Four limits, any one of which denies a capped action:

    steps          at most NS_BUDGET_STEPS steps started in one incident (default 25)
    time           at most NS_BUDGET_SECONDS since the incident opened, by the database clock (default 600)
    rate cap       at most NS_RATE_CAP_ACTIONS_PER_DAY capped actions started on this pipeline since 00:00 UTC (20)
    breaker        NS_CIRCUIT_BREAKER_FAILURES consecutive failed incidents (default 3) open it; it stays open until a
                   human resets it (`python -m nightshift breaker reset --reason ...`)

A failed incident is one whose automation did not hold: it ended `stopped` or `rolled_back_and_escalated`, or it ended
`escalated` after it had already changed something. A published incident breaks the run of failures. An incident
that only held and escalated, with no repair attempted, is the intended restraint, so it neither counts nor breaks it.
The model-call and token budgets are enforced by the client (`llm/budget.py`), from the same settings.
"""

from __future__ import annotations

from dataclasses import dataclass

import psycopg

from nightshift.config import Settings

CAPPED = frozenset(
    {
        "quarantine_rows",
        "dedupe_batch",
        "map_column",
        "cast_column",
        "normalize_file",
        "rerun_ingest",
        "backfill_downstream",
    }
)
BREAKER_FLAG = "breaker_reset"
"""control.flags row whose `set_at` is the moment a human last reset the breaker. Only the control role writes it."""
FAILED_OUTCOMES = ("stopped", "rolled_back_and_escalated")


@dataclass(frozen=True)
class Limits:
    steps: int = 25
    seconds: int = 600
    actions_per_day: int = 20
    breaker_failures: int = 3

    @classmethod
    def from_settings(cls, settings: Settings) -> Limits:
        return cls(
            steps=settings.budget_steps,
            seconds=settings.budget_seconds,
            actions_per_day=settings.rate_cap_actions_per_day,
            breaker_failures=settings.circuit_breaker_failures,
        )


@dataclass(frozen=True)
class Usage:
    incident_steps: int = 0
    incident_seconds: float = 0.0
    actions_today: int = 0
    consecutive_failures: int = 0


def consecutive_failures(connection: psycopg.Connection) -> int:
    """Failed incidents in a row since the last human reset, newest first (see the module docstring)."""
    reset = connection.execute("SELECT set_at FROM control.flags WHERE name = %s", (BREAKER_FLAG,)).fetchone()
    rows = connection.execute(
        "SELECT i.outcome, EXISTS (SELECT 1 FROM staging.idempotency_keys k"
        "   WHERE k.incident_id = i.incident_id AND k.action = ANY(%s) AND k.outcome IN ('done', 'failed'))"
        " FROM staging.incidents i"
        " WHERE i.closed_at IS NOT NULL AND (%s::timestamptz IS NULL OR i.opened_at > %s::timestamptz)"
        " ORDER BY i.opened_at DESC, i.incident_id DESC",
        (sorted(CAPPED), reset[0] if reset else None, reset[0] if reset else None),
    ).fetchall()
    failures = 0
    for outcome, acted in rows:
        if outcome == "published":
            break
        if outcome in FAILED_OUTCOMES or (outcome == "escalated" and acted):
            failures += 1
    return failures


def load_usage(connection: psycopg.Connection, incident_id: str | None) -> Usage:
    steps, seconds = 0, 0.0
    if incident_id is not None:
        row = connection.execute(
            "SELECT (SELECT count(*) FROM staging.idempotency_keys WHERE incident_id = %s),"
            " coalesce((SELECT extract(epoch FROM now() - opened_at)"
            " FROM staging.incidents WHERE incident_id = %s), 0)",
            (incident_id, incident_id),
        ).fetchone()
        if row:
            steps, seconds = int(row[0]), float(row[1])
    today = connection.execute(
        "SELECT count(*) FROM staging.idempotency_keys"
        " WHERE action = ANY(%s) AND started_at >= date_trunc('day', now() AT TIME ZONE 'utc') AT TIME ZONE 'utc'",
        (sorted(CAPPED),),
    ).fetchone()
    return Usage(steps, seconds, int(today[0]) if today else 0, consecutive_failures(connection))
