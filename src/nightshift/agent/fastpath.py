"""Fast-path rules: exact deterministic signatures that skip the model (CLAUDE.md section 10).

A signature matches only when the auditor's findings are EXACTLY the expected set and the database
confirms the one extra fact the repair needs. Anything else is not a fast-path case, and propose()
returns None. There are three:

    fp:duplicate_keys     duplicate_keys alone, and every repeated row is an exact copy of an earlier one
                          -> dedupe_batch
    fp:contracted_rename  schema_contracted_rename alone, and the receipt's own header holds an alias that
                          meta.column_aliases lists -> map_column
    fp:utf8_bom           file_utf8_bom alone, the receipt starts with exactly EF BB BF, is not UTF-16 and has
                          no NUL bytes, and the rest loads -> normalize_file, then rerun_ingest

Every plan still goes through the gate. A clean batch has no repair and no fast-path plan; the loop
verifies and publishes it.

default_response() is NOT a fast path. It is what happens when nothing matched: hold the batch and
escalate. It repairs nothing, so its plan carries source "default_response" and cites default:hold_and_escalate.
"""

from __future__ import annotations

from typing import Any

import psycopg

from nightshift.agent.actions import exact_duplicate_rows, idempotency_key
from nightshift.contracts import Finding, Plan, PlanStep
from nightshift.intake import structure
from nightshift.pipeline.schema import FEED


def _step(incident_id: str, number: int, action: str, args: dict[str, Any], cite: str, effect: str) -> PlanStep:
    step_id = f"s{number}"
    return PlanStep(
        step_id=step_id,
        action=action,
        args=args,
        cites=[cite],
        expected_effect=effect,
        idempotency_key=idempotency_key(incident_id, step_id, action, args),
    )


def _plan(incident_id: str, source: str, steps: list[PlanStep], suffix: str) -> Plan:
    return Plan.create(
        id=f"plan_{incident_id}_{suffix}",
        incident_id=incident_id,
        source=source,  # type: ignore[arg-type]
        steps=steps,
    )


def _receipt(connection: psycopg.Connection, batch_id: str) -> bytes | None:
    row = connection.execute("SELECT content FROM raw.file_receipts WHERE batch_id = %s", (batch_id,)).fetchone()
    return bytes(row[0]) if row else None


def _duplicates(connection: psycopg.Connection, batch_id: str, incident_id: str, found: list[Finding]) -> Plan | None:
    (finding,) = found
    repeated = exact_duplicate_rows(connection, batch_id, ["order_id"])
    if not repeated or len(repeated) != finding.row_count:
        return None  # some repeated key has different content: a conflict, not a duplicate
    step = _step(
        incident_id, 1, "dedupe_batch", {"batch_id": batch_id, "key_columns": ["order_id"]},
        "fp:duplicate_keys", "exact duplicate rows move to quarantine",
    )  # fmt: skip
    return _plan(incident_id, "fast_path", [step], "dedupe")


def _rename(connection: psycopg.Connection, batch_id: str, incident_id: str, found: list[Finding]) -> Plan | None:
    (finding,) = found
    content = _receipt(connection, batch_id)
    if content is None or finding.column is None:
        return None
    aliases = dict(
        connection.execute("SELECT alias, canonical FROM meta.column_aliases WHERE table_name = %s", (FEED,)).fetchall()
    )
    header = structure.inspect_bytes(content).header
    hits = [(position, aliases[name]) for position, name in enumerate(header, start=1) if name in aliases]
    if len(hits) != 1 or hits[0][1] != finding.column:
        return None
    position, canonical = hits[0]
    key = f"col_{position}"
    present = connection.execute(
        "SELECT count(*) FROM staging.order_rows WHERE batch_id = %s AND extra ? %s", (batch_id, key)
    ).fetchone()
    if not present or not present[0]:
        return None
    step = _step(
        incident_id, 1, "map_column", {"batch_id": batch_id, "from_col": key, "to_col": canonical},
        "fp:contracted_rename", "the contracted alias is mapped to its catalog column in staging",
    )  # fmt: skip
    return _plan(incident_id, "fast_path", [step], "rename")


def _bom(connection: psycopg.Connection, batch_id: str, incident_id: str, found: list[Finding]) -> Plan | None:
    content = _receipt(connection, batch_id)
    if content is None or not content.startswith(structure.UTF8_BOM):
        return None
    if content.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in content:
        return None
    if not structure.inspect_bytes(content[len(structure.UTF8_BOM) :]).loadable:
        return None
    normalize = _step(
        incident_id, 1, "normalize_file", {"batch_id": batch_id, "fix": "strip_utf8_bom"},
        "fp:utf8_bom", "a derived copy without the byte-order mark",
    )  # fmt: skip
    reload = _step(
        incident_id, 2, "rerun_ingest", {"batch_id": batch_id}, "fp:utf8_bom", "staging is loaded from the derived copy"
    )
    return _plan(incident_id, "fast_path", [normalize, reload], "bom")


SIGNATURES = {
    "duplicate_keys": _duplicates,
    "schema_contracted_rename": _rename,
    "file_utf8_bom": _bom,
}


def propose(connection: psycopg.Connection, batch_id: str, incident_id: str, findings: list[Finding]) -> Plan | None:
    """A fast-path plan if the findings are exactly one known signature and its facts check out, else None."""
    checks = {finding.check for finding in findings}
    if "closed_period" in checks:
        # a batch for a closed day: whatever else is wrong with it, it is held and a human decides (D-028)
        return default_response(incident_id, batch_id, hold=True, reason="closed_period")
    if len(findings) != 1 or len(checks) != 1:
        return None
    (check,) = checks
    rule = SIGNATURES.get(check)
    return rule(connection, batch_id, incident_id, findings) if rule else None


REASONS = {
    "no_signature": "no fast-path signature matched; a human must decide",
    "no_model": "no model is available for this case (no recorded response and no key); a human must decide",
    "model_budget": "the incident's model budget was spent before a diagnosis; a human must decide",
    "model_rejected": "the model's output was rejected twice; a human must decide",
    "model_error": "the model could not be reached; a human must decide",
    "diagnosis_unknown": "the diagnosis is unknown or not supported by evidence; a human must decide",
    "conflict": "sources conflict with each other or with the data; a human must decide",
    "invalid_plan": "the planner could not produce a valid plan; a human must decide",
    "plan_denied": "the policy gate denied a step of the plan; a human must decide",
    "approval_needed": "the repair needs tier 3 approval (for example a large blast radius); a human must decide",
    "plan_failed": "the repair plan did not complete; a human must decide",
    "verification_failed": "verification failed after the repair; a human must decide",
    "soak_failed": "the soak failed after the repair; a human must decide",
    "publish_failed": "the publish did not complete; a human must decide",
    "published_mismatch": "the published rows did not add up; a human must decide",
    "no_arrival": "no file arrived by the learned deadline; a human must decide",
    "closed_period": "the batch is for a closed day (past the provisional window); changing it is a human decision",
}


def default_response(
    incident_id: str, batch_id: str | None, *, hold: bool = True, reason: str = "no_signature", first_step: int = 1
) -> Plan:
    """Nothing matched: hold the batch (if there is one) and escalate. Repairs nothing, changes no value.

    `reason` is a key of REASONS, never free text. `first_step` keeps step ids (and so idempotency keys) distinct from
    an earlier plan of the same incident."""
    steps: list[PlanStep] = []
    if batch_id is not None and hold:
        steps.append(
            _step(
                incident_id,
                first_step,
                "hold_batch",
                {"batch_id": batch_id},
                "default:hold_and_escalate",
                "the batch cannot be published",
            )  # fmt: skip
        )
    steps.append(
        _step(
            incident_id,
            first_step + len(steps),
            "escalate",
            {"incident_id": incident_id, "reason": REASONS.get(reason, REASONS["no_signature"])},
            "default:hold_and_escalate",
            "an escalation draft is written and the incident is marked escalated",
        )  # fmt: skip
    )
    return _plan(incident_id, "default_response", steps, "escalate")
