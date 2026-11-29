"""The verifier (CLAUDE.md section 9, "Verifier checks"): independent of the agent's own account.

It reads the database and the landed bytes itself. It never takes the executor's word, and it does not
look at what the plan said it did. Checks, before anything is published:

  auditor_clean      re-run the auditor on staging: no finding at all
  conservation       rows and SUM(amount) in the landed file = staging + quarantine
  grain              COUNT(*) = COUNT(DISTINCT order_id) in what will publish, and no key is empty
  raw_unchanged      the receipt still hashes to its recorded SHA-256, and the landed file on disk (if it
                     is still there) still matches it

Then it asks the database to record the verification. prod.record_verification recomputes grain,
conservation and the staging fingerprint itself, so a pass here is never enough on its own: the batch
publishes only if the database's own recomputation agrees. Pass means the caller may publish; fail means
the caller rolls back and escalates.

After a publish, verify_published checks the same invariants against prod (rows and amounts published plus
quarantined equal the raw file), so a publish that went wrong is caught and its snapshot restored.

The raw file's row count and sum come from parsing the receipt's bytes, never from raw.order_rows, which is
empty for a file that was held at intake.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg

from nightshift.audit.checks import audit_batch
from nightshift.audit.profile import is_null, parse_number
from nightshift.control.trace import TraceWriter
from nightshift.intake import structure


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: dict[str, Any]


@dataclass(frozen=True)
class Verification:
    batch_id: str
    passed: bool
    checks: tuple[Check, ...]
    raw_rows: int
    raw_sum: Decimal
    database_agrees: bool | None
    """What prod.record_verification decided, or None if it was not asked (a check had already failed)."""


def raw_file_totals(content: bytes) -> tuple[int, Decimal]:
    """Rows and SUM(amount) of the landed file, parsed from its bytes with the strict number parser."""
    inspection = structure.inspect_bytes(content)
    if "amount" not in inspection.header:
        return inspection.data_rows, Decimal(0)
    index = inspection.header.index("amount")
    total = Decimal(0)
    for row in inspection.rows:
        if len(row) > index and not is_null(row[index]):
            number = parse_number(row[index])
            if number is not None:
                total += number
    return inspection.data_rows, total


def _sum_amounts(connection: psycopg.Connection, table: str, batch_id: str) -> tuple[int, Decimal]:
    rows = connection.execute(f"SELECT amount FROM {table} WHERE batch_id = %s", (batch_id,)).fetchall()  # type: ignore[arg-type]  # noqa: S608
    total = Decimal(0)
    for (amount,) in rows:
        number = parse_number(amount) if isinstance(amount, str) else amount
        if number is not None:
            total += Decimal(number)
    return len(rows), total


def _receipt(connection: psycopg.Connection, batch_id: str) -> tuple[bytes, str]:
    row = connection.execute(
        "SELECT content, sha256 FROM raw.file_receipts WHERE batch_id = %s", (batch_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"no receipt for batch {batch_id!r}")
    return bytes(row[0]), str(row[1])


def check_auditor_clean(connection: psycopg.Connection, batch_id: str, trace: TraceWriter | None) -> Check:
    findings = audit_batch(connection, batch_id, trace=trace).findings
    return Check(
        "auditor_clean", not findings, {"findings": len(findings), "checks": sorted({f.check for f in findings})}
    )


def check_conservation(connection: psycopg.Connection, batch_id: str, raw_rows: int, raw_sum: Decimal) -> Check:
    staged_rows, staged_sum = _sum_amounts(connection, "staging.order_rows", batch_id)
    held_rows, held_sum = _sum_amounts(connection, "quarantine.order_rows", batch_id)
    ok = staged_rows + held_rows == raw_rows and staged_sum + held_sum == raw_sum
    return Check(
        "conservation",
        ok,
        {
            "raw_rows": raw_rows, "staging_rows": staged_rows, "quarantined_rows": held_rows,
            "raw_sum": str(raw_sum), "staging_sum": str(staged_sum), "quarantined_sum": str(held_sum),
        },
    )  # fmt: skip


def check_grain(connection: psycopg.Connection, batch_id: str) -> Check:
    row = connection.execute(
        "SELECT count(*), count(DISTINCT order_id) FILTER (WHERE order_id IS NOT NULL AND btrim(order_id) <> '')"
        " FROM staging.order_rows WHERE batch_id = %s",
        (batch_id,),
    ).fetchone()
    assert row is not None
    return Check("grain", row[0] == row[1] and row[0] > 0, {"rows": row[0], "distinct_keys": row[1]})


def check_raw_unchanged(connection: psycopg.Connection, batch_id: str, landed: Path | None) -> Check:
    content, recorded = _receipt(connection, batch_id)
    detail: dict[str, Any] = {"receipt_matches_hash": hashlib.sha256(content).hexdigest() == recorded}
    ok = bool(detail["receipt_matches_hash"])
    if landed is not None and landed.exists():
        detail["landed_file_matches"] = hashlib.sha256(landed.read_bytes()).hexdigest() == recorded
        ok = ok and bool(detail["landed_file_matches"])
    else:
        detail["landed_file_checked"] = False
    return Check("raw_unchanged", ok, detail)


def check_root_cause(auditor: Check, causes: list[str | None]) -> Check:
    """The diagnosed root cause's own check must now pass: the auditor check the hypothesis said it explains no longer
    fires. A hypothesis that named no known check cannot be verified, so it fails closed."""
    remaining = set(auditor.detail["checks"])
    named = [c for c in causes if c]
    unnamed = len(causes) - len(named)
    still = sorted(c for c in named if c in remaining)
    return Check(
        "root_cause_cleared",
        bool(named) and not unnamed and not still,
        {"causes": sorted(set(named)), "still_present": still, "unnamed": unnamed},
    )


def verify_batch(
    connection: psycopg.Connection,
    trace: TraceWriter,
    batch_id: str,
    incident_id: str | None,
    *,
    landed: Path | None = None,
    root_causes: list[str | None] | None = None,
) -> Verification:
    """Run every check, then have the database record the result. Traces one event with all of it.

    `root_causes` (a model-diagnosed repair only) lists the auditor check each cited hypothesis claims to explain."""
    content, _ = _receipt(connection, batch_id)
    raw_rows, raw_sum = raw_file_totals(content)
    checks = [
        check_auditor_clean(connection, batch_id, trace),
        check_conservation(connection, batch_id, raw_rows, raw_sum),
        check_grain(connection, batch_id),
        check_raw_unchanged(connection, batch_id, landed),
    ]
    if root_causes is not None:
        checks.append(check_root_cause(checks[0], root_causes))
    findings = int(checks[0].detail["findings"])
    row = connection.execute(
        "SELECT prod.record_verification(%s, %s, %s, %s, %s::jsonb)",
        (batch_id, findings, raw_rows, raw_sum, json.dumps({"python_checks_passed": all(c.passed for c in checks)})),
    ).fetchone()
    database_agrees = bool(row[0]) if row else False
    passed = all(c.passed for c in checks) and database_agrees
    trace.append(
        actor="verifier",
        saw=f"the state of {batch_id} before any publish, read from the database and the landed bytes",
        decided="verified: safe to publish" if passed else "verification failed: do not publish",
        tool="verify_batch",
        args={"batch_id": batch_id},
        result={
            "passed": passed,
            "database_agrees": database_agrees,
            "checks": [{"name": c.name, "passed": c.passed, **c.detail} for c in checks],
        },
        outcome="ok" if passed else "denied",
        incident_id=incident_id,
    )
    return Verification(batch_id, passed, tuple(checks), raw_rows, raw_sum, database_agrees)


def verify_published(
    connection: psycopg.Connection,
    trace: TraceWriter,
    batch_id: str,
    incident_id: str | None,
    raw_rows: int,
    raw_sum: Decimal,
) -> Check:
    """After a publish: prod's rows and amounts for the batch, plus quarantine, equal the raw file."""
    published_rows, published_sum = _sum_amounts(connection, "prod.orders", batch_id)
    held_rows, held_sum = _sum_amounts(connection, "quarantine.order_rows", batch_id)
    ledger = connection.execute(
        "SELECT l.row_count, l.sha256 = r.sha256 FROM prod.batch_ledger l JOIN raw.file_receipts r USING (batch_id)"
        " WHERE batch_id = %s",
        (batch_id,),
    ).fetchone()
    keys = connection.execute(
        "SELECT count(*), count(DISTINCT order_id) FROM prod.orders WHERE batch_id = %s", (batch_id,)
    ).fetchone()
    assert keys is not None
    ok = (
        published_rows + held_rows == raw_rows
        and published_sum + held_sum == raw_sum
        and keys[0] == keys[1]
        and ledger is not None
        and ledger[0] == published_rows
        and bool(ledger[1])
    )
    check = Check(
        "published_conservation",
        ok,
        {
            "raw_rows": raw_rows, "published_rows": published_rows, "quarantined_rows": held_rows,
            "raw_sum": str(raw_sum), "published_sum": str(published_sum), "quarantined_sum": str(held_sum),
            "grain_ok": keys[0] == keys[1], "ledger_matches": ledger is not None and ledger[0] == published_rows,
        },
    )  # fmt: skip
    trace.append(
        actor="verifier",
        saw=f"prod after publishing {batch_id}",
        decided="published rows and amounts add up" if ok else "published rows or amounts do not add up: restore",
        tool="verify_published",
        args={"batch_id": batch_id},
        result={"passed": ok, **check.detail},
        outcome="ok" if ok else "denied",
        incident_id=incident_id,
    )
    return check


async def run_soak(
    connection: psycopg.Connection,
    trace: TraceWriter,
    batch_id: str,
    incident_id: str | None,
    seconds: float,
    *,
    landed: Path | None = None,
    sleep: Any = asyncio.sleep,
    interval: float = 1.0,
) -> Check:
    """Watch a verified batch for `seconds` before it may publish (CLAUDE.md section 9, rule 5).

    Every publish here feeds daily_revenue, which is critical, so none skips this. Each round re-reads the database
    and the landed bytes: the kill and automation switches are still as they were, the batch's staged rows still have
    exactly the fingerprint the verification recorded (nothing was edited after it passed), rows and amounts still
    add up to the raw file, the grain still holds and the raw file is unchanged. Any round that fails fails the soak.
    The result is written to staging.soak_state, which the gate reads."""
    verification = connection.execute(
        "SELECT staging_fingerprint, passed FROM control.verifications WHERE batch_id = %s AND NOT consumed"
        " ORDER BY verification_id DESC LIMIT 1",
        (batch_id,),
    ).fetchone()
    content, _ = _receipt(connection, batch_id)
    raw_rows, raw_sum = raw_file_totals(content)
    rounds = max(1, math.ceil(seconds / interval)) if seconds > 0 else 1
    pause = seconds / rounds if seconds > 0 else 0.0
    outcomes: list[dict[str, Any]] = []
    for _ in range(rounds):
        if pause:  # the window really lasts `seconds`: one pause before each round, the last included
            await sleep(pause)
        flags = dict(connection.execute("SELECT name, value FROM control.flags").fetchall())
        fingerprint = connection.execute("SELECT prod.staging_fingerprint(%s)", (batch_id,)).fetchone()
        round_checks = {
            "switches_unchanged": flags.get("kill_switch", "off") == "off" and flags.get("automation", "on") == "on",
            "verification_still_valid": verification is not None and bool(verification[1]),
            "staging_fingerprint_unchanged": verification is not None
            and fingerprint is not None
            and fingerprint[0] == verification[0],
            "conservation": check_conservation(connection, batch_id, raw_rows, raw_sum).passed,
            "grain": check_grain(connection, batch_id).passed,
            "raw_unchanged": check_raw_unchanged(connection, batch_id, landed).passed,
        }
        outcomes.append(round_checks)
    passed = all(all(r.values()) for r in outcomes)
    failed = sorted({name for r in outcomes for name, ok in r.items() if not ok})
    connection.execute(
        "INSERT INTO staging.soak_state (batch_id, passed, seconds, details) VALUES (%s, %s, %s, %s::jsonb)"
        " ON CONFLICT (batch_id) DO UPDATE SET passed = EXCLUDED.passed, seconds = EXCLUDED.seconds,"
        " details = EXCLUDED.details, completed_at = now()",
        (batch_id, passed, seconds, json.dumps({"rounds": rounds, "failed": failed})),
    )
    check = Check("soak", passed, {"seconds": seconds, "rounds": rounds, "failed_checks": failed})
    trace.append(
        actor="verifier",
        saw=f"{batch_id} was watched for {seconds} seconds ({rounds} round(s)) before publishing",
        decided="the soak passed" if passed else f"the soak failed: {', '.join(failed)}",
        tool="soak",
        args={"batch_id": batch_id},
        result={"passed": passed, **check.detail},
        outcome="ok" if passed else "denied",
        incident_id=incident_id,
    )
    return check
