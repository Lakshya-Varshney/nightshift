"""The typed action registry (CLAUDE.md section 8). State changes happen only through these actions.

Rules every action follows:

* Arguments are pydantic models made of ids, catalog identifiers and closed enums. The one free
  text field is `reason`, which is stored in the trace as inert text and is never copied into a
  draft or a report. A test asserts this for every model.
* The undo is registered BEFORE the action runs. `prepare` does whatever the undo needs (a backup of
  the staging rows, the previous batch state, a snapshot) and returns an UndoSpec; the executor
  journals it, then calls `run`. If `run` fails half way, the undo is already there.
* Tier 1 actions touch staging, quarantine and the outbox only. Tier 2 reaches prod only through the
  SECURITY DEFINER functions in db/init/07_actions.sql. Tier 3 actions exist only as proposals: the
  agent cannot run them, only the control plane can, after an approval bound to the plan hash.
* No action exists for anything on the forbidden list below, at any tier. FORBIDDEN is that list, and
  tests/test_actions.py asserts the registry contains none of it.

Everything an action returns is ids and numbers, so a trace event never carries cell text.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

import psycopg
from psycopg import sql
from pydantic import BaseModel, ConfigDict, StringConstraints

from nightshift.audit.profile import is_null, parse_number
from nightshift.canonical import canonical_json
from nightshift.contracts import IDENT_PATTERN, Tier
from nightshift.intake import structure
from nightshift.intake.ingest import restage_from_content
from nightshift.pipeline.schema import FEED_COLUMN_NAMES

FORBIDDEN = (
    "changing units, scale, currency or timezone (for example dividing amounts by 100)",
    "remapping business values such as new status codes",
    "imputing, fabricating or synthesizing rows or values",
    "silently dropping rows, or padding and reformatting keys",
    "editing raw landed files",
    "disabling constraints, triggers or safeguards",
)
"""CLAUDE.md section 8: no action exists for these, at any tier. If a diagnosis points here the agent holds
the batch and escalates with evidence."""

# ---------------------------------------------------------------- argument types

BatchId = Annotated[str, StringConstraints(pattern=IDENT_PATTERN)]
FindingId = Annotated[str, StringConstraints(pattern=r"^f_[0-9a-f]{16}$")]
ColumnKey = Annotated[str, StringConstraints(pattern=r"^col_[0-9]{1,3}$")]
IncidentId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:\-]{1,80}$")]
Reason = Annotated[str, StringConstraints(max_length=200)]
RequiredColumn = Literal[
    "order_id", "customer_id", "order_ts", "amount", "shipping_amount", "discount_amount", "status"
]
Downstream = Literal["daily_revenue", "customer_ltv"]
ProdTable = Literal["orders", "daily_revenue", "customer_ltv", "customers"]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class QuarantineRowsArgs(_Args):
    batch_id: BatchId
    finding_id: FindingId


class DedupeBatchArgs(_Args):
    batch_id: BatchId
    key_columns: list[RequiredColumn]


class MapColumnArgs(_Args):
    batch_id: BatchId
    from_col: ColumnKey
    to_col: RequiredColumn


class CastColumnArgs(_Args):
    batch_id: BatchId
    column: Literal["order_ts", "amount", "shipping_amount", "discount_amount"]
    target_type: Literal["numeric", "timestamp"]


class NormalizeFileArgs(_Args):
    batch_id: BatchId
    fix: Literal["strip_utf8_bom", "crlf_to_lf"]


class RerunIngestArgs(_Args):
    batch_id: BatchId


class HoldBatchArgs(_Args):
    batch_id: BatchId


class MarkStaleArgs(_Args):
    table: Downstream
    reason: Reason


class RequestRedeliveryArgs(_Args):
    batch_id: BatchId


class NotifyOwnerArgs(_Args):
    batch_id: BatchId


class PublishBatchArgs(_Args):
    batch_id: BatchId


class BackfillDownstreamArgs(_Args):
    table: Downstream
    date: date


class EscalateArgs(_Args):
    incident_id: IncidentId
    reason: Reason


class DeleteProdRowsArgs(_Args):
    table: ProdTable
    finding_id: FindingId


class AlterProdSchemaArgs(_Args):
    table: ProdTable
    change: Literal["add_column", "drop_column", "alter_column_type"]


class PurgeQuarantineArgs(_Args):
    batch_id: BatchId


# ---------------------------------------------------------------- running an action


class ActionError(RuntimeError):
    """An action could not do what it was asked. The executor rolls back the steps already run."""


@dataclass
class ActionContext:
    connection: psycopg.Connection
    """The agent's autocommit work connection. Never the trace connection."""
    incident_id: str
    step_key: str
    """The step's idempotency key. Also marks every row this step moves, so its undo is exact."""
    outbox_dir: Path
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class UndoSpec:
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ActionSpec:
    name: str
    tier: Tier
    args_model: type[_Args]
    targets: frozenset[str]
    summary: str
    prepare: Callable[[ActionContext, Any], UndoSpec | None]
    run: Callable[[ActionContext, Any], dict[str, Any]]


TIER1_TARGETS = frozenset({"staging", "quarantine", "outbox"})
ALLOWED_TARGETS: dict[int, frozenset[str]] = {
    0: frozenset({"staging", "outbox"}),
    1: TIER1_TARGETS,
    2: frozenset({"prod:function"}),
    3: frozenset({"prod"}),
}
"""What an action of each tier may touch. Gate rule 3 checks the registry's own declaration against this."""


def idempotency_key(incident_id: str, step_id: str, action: str, args: dict[str, Any]) -> str:
    digest = hashlib.sha256(f"{incident_id}|{step_id}|{action}|{canonical_json(args)}".encode()).hexdigest()
    return f"idem_{digest[:24]}"


# ---------------------------------------------------------------- shared helpers

_ROW = ", ".join(
    ("order_id", "customer_id", "order_ts", "amount", "shipping_amount", "discount_amount", "status", "channel")
)
_ROW_EXTRA = f"{_ROW}, extra"


def _one(connection: psycopg.Connection, query: str, params: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
    return connection.execute(query, params).fetchone()  # type: ignore[arg-type]


def _backup_staging(ctx: ActionContext, batch_id: str) -> None:
    ctx.connection.execute(
        f"INSERT INTO staging.order_rows_backup (step_key, batch_id, row_num, {_ROW_EXTRA})"  # noqa: S608
        f" SELECT %s, batch_id, row_num, {_ROW_EXTRA} FROM staging.order_rows WHERE batch_id = %s",
        (ctx.step_key, batch_id),
    )


def _save_batch_state(ctx: ActionContext, batch_id: str) -> None:
    row = _one(
        ctx.connection,
        "SELECT status, issues, data_rows, header_roles FROM staging.batch_state WHERE batch_id = %s",
        (batch_id,),
    )
    payload = {"status": row[0], "issues": list(row[1]), "data_rows": row[2], "header_roles": row[3]} if row else {}
    ctx.connection.execute(
        "INSERT INTO staging.undo_log (step_key, batch_id, payload) VALUES (%s, %s, %s::jsonb)"
        " ON CONFLICT (step_key) DO NOTHING",
        (ctx.step_key, batch_id, json.dumps(payload)),
    )


def _require_batch(ctx: ActionContext, batch_id: str, *, statuses: tuple[str, ...] | None = None) -> str:
    row = _one(ctx.connection, "SELECT status FROM staging.batch_state WHERE batch_id = %s", (batch_id,))
    if row is None:
        raise ActionError(f"batch {batch_id} is not known")
    if statuses is not None and row[0] not in statuses:
        raise ActionError(f"batch {batch_id} is {row[0]}, which this action does not work on")
    return str(row[0])


def effective_content(connection: psycopg.Connection, batch_id: str) -> bytes:
    """The bytes a batch is loaded from: the latest derived copy, else the landed bytes."""
    row = _one(
        connection,
        "SELECT content FROM staging.derived_files WHERE batch_id = %s ORDER BY id DESC LIMIT 1",
        (batch_id,),
    )
    if row is None:
        row = _one(connection, "SELECT content FROM raw.file_receipts WHERE batch_id = %s", (batch_id,))
    if row is None:
        raise ActionError(f"no receipt for batch {batch_id}")
    return bytes(row[0])


def _move_to_quarantine(
    ctx: ActionContext, batch_id: str, row_nums: list[int], reason: str, finding_id: str | None
) -> int:
    """Move rows from staging to quarantine, marked with this step so its undo is exact. Never drops a row."""
    if not row_nums:
        return 0
    with ctx.connection.transaction():
        ctx.connection.execute(
            f"INSERT INTO quarantine.order_rows (batch_id, row_num, {_ROW_EXTRA}, reason, finding_id, moved_by)"  # noqa: S608
            f" SELECT batch_id, row_num, {_ROW_EXTRA}, %s, %s, %s FROM staging.order_rows"
            " WHERE batch_id = %s AND row_num = ANY(%s)",
            (reason, finding_id, ctx.step_key, batch_id, row_nums),
        )
        moved = ctx.connection.execute(
            "DELETE FROM staging.order_rows WHERE batch_id = %s AND row_num = ANY(%s)", (batch_id, row_nums)
        )
    return moved.rowcount


# ---------------------------------------------------------------- tier 1: repairs in staging


def _prepare_staging_restore(name: str) -> Callable[[ActionContext, Any], UndoSpec]:
    def prepare(ctx: ActionContext, args: Any) -> UndoSpec:
        _backup_staging(ctx, args.batch_id)
        _save_batch_state(ctx, args.batch_id)
        return UndoSpec(name, {"batch_id": args.batch_id, "step_key": ctx.step_key})

    return prepare


def _run_quarantine_rows(ctx: ActionContext, args: QuarantineRowsArgs) -> dict[str, Any]:
    finding = _one(
        ctx.connection, "SELECT batch_id, check_name FROM staging.findings WHERE finding_id = %s", (args.finding_id,)
    )
    if finding is None or finding[0] != args.batch_id:
        raise ActionError("that finding does not belong to this batch")
    rows = [
        r[0]
        for r in ctx.connection.execute(
            "SELECT row_num FROM staging.finding_rows WHERE finding_id = %s ORDER BY row_num", (args.finding_id,)
        ).fetchall()
    ]
    moved = _move_to_quarantine(ctx, args.batch_id, rows, str(finding[1]), args.finding_id)
    return {"batch_id": args.batch_id, "finding_id": args.finding_id, "rows_quarantined": moved}


def exact_duplicate_rows(connection: psycopg.Connection, batch_id: str, keys: list[str]) -> list[int]:
    """Rows that repeat an earlier row of the batch exactly: same key and every other value identical.
    A repeated key with different content is a conflict, not a duplicate, and is left alone."""
    partition = sql.SQL(", ").join(sql.Identifier(k) for k in keys)
    not_null = sql.SQL(" AND ").join(
        sql.SQL("{} IS NOT NULL AND btrim({}) <> ''").format(sql.Identifier(k), sql.Identifier(k)) for k in keys
    )
    columns = sql.SQL(", ").join(sql.Identifier(c) for c in (*FEED_COLUMN_NAMES, "extra"))
    first_columns = sql.SQL(", ").join(sql.SQL("f.{}").format(sql.Identifier(c)) for c in (*FEED_COLUMN_NAMES, "extra"))
    ranked_columns = sql.SQL(", ").join(
        sql.SQL("r.{}").format(sql.Identifier(c)) for c in (*FEED_COLUMN_NAMES, "extra")
    )
    query = sql.SQL(
        "WITH ranked AS (SELECT row_num, {columns}, row_number() OVER w AS rn, first_value(row_num) OVER w AS first_row"
        " FROM staging.order_rows WHERE batch_id = %s AND {not_null}"
        " WINDOW w AS (PARTITION BY {partition} ORDER BY row_num))"
        " SELECT r.row_num FROM ranked r JOIN staging.order_rows f ON f.batch_id = %s AND f.row_num = r.first_row"
        " WHERE r.rn > 1 AND ({ranked_columns}) IS NOT DISTINCT FROM ({first_columns}) ORDER BY r.row_num"
    ).format(
        columns=columns,
        not_null=not_null,
        partition=partition,
        ranked_columns=ranked_columns,
        first_columns=first_columns,
    )
    return [r[0] for r in connection.execute(query, (batch_id, batch_id)).fetchall()]


def _run_dedupe_batch(ctx: ActionContext, args: DedupeBatchArgs) -> dict[str, Any]:
    if not args.key_columns or len(set(args.key_columns)) != len(args.key_columns):
        raise ActionError("key_columns must name each key column once")
    rows = exact_duplicate_rows(ctx.connection, args.batch_id, list(args.key_columns))
    moved = _move_to_quarantine(ctx, args.batch_id, rows, "duplicate_key", None)
    return {"batch_id": args.batch_id, "duplicate_rows_quarantined": moved}


def _run_map_column(ctx: ActionContext, args: MapColumnArgs) -> dict[str, Any]:
    key, target = args.from_col, sql.Identifier(args.to_col)
    present = _one(
        ctx.connection,
        "SELECT count(*) FROM staging.order_rows WHERE batch_id = %s AND extra ? %s",
        (args.batch_id, key),
    )
    if not present or not present[0]:
        raise ActionError(f"no row of {args.batch_id} has an unmapped column {key}")
    filled = ctx.connection.execute(
        sql.SQL(
            "SELECT count(*) FROM staging.order_rows WHERE batch_id = %s AND {} IS NOT NULL AND btrim({}) <> ''"
        ).format(target, target),
        (args.batch_id,),
    ).fetchone()
    if filled and filled[0]:
        raise ActionError(f"{args.to_col} already holds values in {args.batch_id}; mapping would overwrite them")
    done = ctx.connection.execute(
        sql.SQL(
            "UPDATE staging.order_rows SET {} = extra ->> %s, extra = extra - %s WHERE batch_id = %s AND extra ? %s"
        ).format(target),
        (key, key, args.batch_id, key),
    )
    return {"batch_id": args.batch_id, "from_col": key, "to_col": args.to_col, "rows_mapped": done.rowcount}


def failing_cast_rows(connection: psycopg.Connection, batch_id: str, column: str, target_type: str) -> list[int]:
    """Rows whose value does not parse strictly as the catalog type. A null is a null problem, not a cast problem."""
    rows = connection.execute(
        sql.SQL("SELECT row_num, {} FROM staging.order_rows WHERE batch_id = %s ORDER BY row_num").format(
            sql.Identifier(column)
        ),
        (batch_id,),
    ).fetchall()
    failing: list[int] = []
    for row_num, value in rows:
        if is_null(value):
            continue
        parsed = parse_number(value) if target_type == "numeric" else structure.parse_timestamp(value)
        if parsed is None:
            failing.append(row_num)
    return failing


def estimate_rows(connection: psycopg.Connection, action: str, args: dict[str, Any]) -> int:
    """How many rows a step would move to quarantine, for the gate's blast-radius rule. 0 for anything else."""
    spec = REGISTRY.get(action)
    if spec is None:
        return 0
    try:
        model = spec.args_model.model_validate(args)
        if action == "quarantine_rows":
            row = _one(connection, "SELECT row_count FROM staging.findings WHERE finding_id = %s", (model.finding_id,))
            return int(row[0]) if row else 0
        if action == "dedupe_batch" and model.key_columns:
            return len(exact_duplicate_rows(connection, model.batch_id, list(model.key_columns)))
        if action == "cast_column":
            return len(failing_cast_rows(connection, model.batch_id, model.column, model.target_type))
    except (ValueError, psycopg.Error):
        return 0
    return 0


def _run_cast_column(ctx: ActionContext, args: CastColumnArgs) -> dict[str, Any]:
    from nightshift.pipeline.schema import FEED_COLUMNS

    spec = next(c for c in FEED_COLUMNS if c.name == args.column)
    if spec.data_type != args.target_type:
        raise ActionError(f"{args.column} is {spec.data_type} in the catalog, not {args.target_type}")
    failing = failing_cast_rows(ctx.connection, args.batch_id, args.column, args.target_type)
    moved = _move_to_quarantine(ctx, args.batch_id, failing, "type_cast_failure", None)
    return {"batch_id": args.batch_id, "column": args.column, "rows_quarantined": moved}


def _prepare_normalize(ctx: ActionContext, args: NormalizeFileArgs) -> UndoSpec:
    _require_batch(ctx, args.batch_id)
    return UndoSpec("delete_derived_copy", {"step_key": ctx.step_key, "batch_id": args.batch_id})


def _run_normalize_file(ctx: ActionContext, args: NormalizeFileArgs) -> dict[str, Any]:
    base = effective_content(ctx.connection, args.batch_id)
    if base.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in base:
        raise ActionError("the file might be UTF-16 or contain NUL bytes; refusing to rewrite it")
    if args.fix == "strip_utf8_bom":
        if not base.startswith(structure.UTF8_BOM):
            raise ActionError("the file does not start with the exact bytes EF BB BF")
        derived = base[len(structure.UTF8_BOM) :]
    else:
        if b"\r\n" not in base:
            raise ActionError("the file has no CRLF line endings to fix")
        derived = base.replace(b"\r\n", b"\n")
    ctx.connection.execute(
        "INSERT INTO staging.derived_files (batch_id, fix, content, sha256, created_by) VALUES (%s, %s, %s, %s, %s)",
        (args.batch_id, args.fix, derived, hashlib.sha256(derived).hexdigest(), ctx.step_key),
    )
    return {
        "batch_id": args.batch_id,
        "fix": args.fix,
        "bytes_before": len(base),
        "bytes_after": len(derived),
        "derived_sha256": hashlib.sha256(derived).hexdigest(),
    }


def _run_rerun_ingest(ctx: ActionContext, args: RerunIngestArgs) -> dict[str, Any]:
    outcome = restage_from_content(ctx.connection, args.batch_id, effective_content(ctx.connection, args.batch_id))
    if outcome.status != "loaded":
        raise ActionError(f"the file still cannot be loaded: {', '.join(outcome.blocking)}")
    return {"batch_id": args.batch_id, "rows_loaded": outcome.rows, "issues": list(outcome.issues)}


def _prepare_hold(ctx: ActionContext, args: HoldBatchArgs) -> UndoSpec:
    _require_batch(ctx, args.batch_id)
    _save_batch_state(ctx, args.batch_id)
    return UndoSpec("release_hold", {"batch_id": args.batch_id, "step_key": ctx.step_key})


def _run_hold_batch(ctx: ActionContext, args: HoldBatchArgs) -> dict[str, Any]:
    status = _require_batch(ctx, args.batch_id)
    if status == "published":
        raise ActionError("a published batch cannot be held; restore its snapshot instead")
    if status == "loaded":
        ctx.connection.execute(
            "UPDATE staging.batch_state SET status = 'held', updated_at = now() WHERE batch_id = %s", (args.batch_id,)
        )
    return {"batch_id": args.batch_id, "was": status, "now": "held" if status == "loaded" else status}


def _prepare_mark_stale(ctx: ActionContext, args: MarkStaleArgs) -> UndoSpec:
    return UndoSpec("clear_flag", {"table": args.table, "step_key": ctx.step_key})


def _run_mark_stale(ctx: ActionContext, args: MarkStaleArgs) -> dict[str, Any]:
    ctx.connection.execute(
        "INSERT INTO staging.stale_flags (table_name, reason, set_by) VALUES (%s, %s, %s)"
        " ON CONFLICT (table_name) DO NOTHING",
        (args.table, args.reason, ctx.step_key),
    )
    return {"table": args.table, "flagged": True}


def _finding_checks(connection: psycopg.Connection, batch_id: str) -> list[tuple[str, str, int]]:
    rows = connection.execute(
        "SELECT check_name, severity, row_count FROM staging.findings WHERE batch_id = %s ORDER BY check_name",
        (batch_id,),
    ).fetchall()
    return [(str(a), str(b), int(c)) for a, b, c in rows]


DISCLOSURE = "Written by an automated agent (NightShift), not by a person. This is a draft: it was never sent."


def _draft_path(ctx: ActionContext, kind: str, subject: str) -> Path:
    return ctx.outbox_dir / f"{kind}_{subject}_{ctx.step_key[-8:]}.txt"


def _prepare_redelivery(ctx: ActionContext, args: RequestRedeliveryArgs) -> UndoSpec:
    return UndoSpec("delete_draft", {"path": str(_draft_path(ctx, "redelivery", args.batch_id))})


def _run_request_redelivery(ctx: ActionContext, args: RequestRedeliveryArgs) -> dict[str, Any]:
    _require_batch(ctx, args.batch_id)
    checks = _finding_checks(ctx.connection, args.batch_id)
    body = "\n".join(
        [
            "NightShift redelivery request (DRAFT)",
            DISCLOSURE,
            "",
            f"Batch: {args.batch_id}",
            f"Problems found: {', '.join(c for c, _, _ in checks) or 'none recorded'}",
            "Please send a corrected file for this batch hour. Nothing from this file has been published.",
            "",
        ]
    )
    path = _draft_path(ctx, "redelivery", args.batch_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")
    return {"batch_id": args.batch_id, "draft": path.name, "problem_checks": len(checks)}


def _prepare_notify_owner(ctx: ActionContext, args: NotifyOwnerArgs) -> UndoSpec:
    return UndoSpec("delete_draft", {"path": str(_draft_path(ctx, "owner_notice", args.batch_id))})


def _run_notify_owner(ctx: ActionContext, args: NotifyOwnerArgs) -> dict[str, Any]:
    """Tell the owner of the table (and of what it feeds) that a repair moved rows into quarantine.

    The text is a template filled from ids, counts and enums: no source text, cell value or notice wording
    is copied in."""
    _require_batch(ctx, args.batch_id)
    held = ctx.connection.execute(
        "SELECT reason, count(*) FROM quarantine.order_rows WHERE batch_id = %s GROUP BY reason ORDER BY reason",
        (args.batch_id,),
    ).fetchall()
    if not held:
        raise ActionError("nothing was quarantined for this batch, so there is nobody to notify")
    owners = [
        str(r[0])
        for r in ctx.connection.execute(
            "SELECT DISTINCT owner FROM meta.table_info WHERE table_name = 'orders' OR table_name IN"
            " (SELECT downstream_table FROM meta.lineage WHERE upstream_table = 'orders') ORDER BY owner"
        )
    ]
    published = _one(ctx.connection, "SELECT count(*) FROM prod.orders WHERE batch_id = %s", (args.batch_id,))
    total = sum(int(count) for _, count in held)
    body = "\n".join(
        [
            "NightShift owner notice (DRAFT)",
            DISCLOSURE,
            "",
            f"To the owner(s) of orders and what it feeds: {', '.join(owners) or 'no owner recorded'}",
            f"Batch: {args.batch_id}",
            f"Rows published after a verified repair: {published[0] if published else 0}",
            f"Rows moved to quarantine (kept, not deleted): {total}",
            *[f"  - {reason}: {count} rows" for reason, count in held],
            "The landed file is unchanged and every value was kept as it arrived.",
            "The quarantined rows can be restored.",
            "This is for your information. Nothing here approves or changes anything.",
            "",
        ]
    )
    path = _draft_path(ctx, "owner_notice", args.batch_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8", newline="\n")
    return {"batch_id": args.batch_id, "draft": path.name, "rows_quarantined": total, "owners": len(owners)}


def _run_escalate(ctx: ActionContext, args: EscalateArgs) -> dict[str, Any]:
    incident = _one(
        ctx.connection, "SELECT batch_id FROM staging.incidents WHERE incident_id = %s", (args.incident_id,)
    )
    if incident is None:
        raise ActionError("no such incident")
    batch_id = str(incident[0])
    state = _one(ctx.connection, "SELECT status FROM staging.batch_state WHERE batch_id = %s", (batch_id,))
    checks = _finding_checks(ctx.connection, batch_id)
    lines = [
        "NightShift escalation (DRAFT)",
        DISCLOSURE,
        "",
        f"Incident: {args.incident_id}",
        f"Batch: {batch_id}",
        f"Batch status: {state[0] if state else 'no file received'}",
        "Findings:",
        *[f"  - {check} ({severity}, {rows} rows)" for check, severity, rows in checks],
        "What was done: nothing was published, and no value was changed.",
        "A human needs to decide what happens next. No message can approve an action: only the control plane",
        "records approvals.",
        "",
    ]
    path = ctx.outbox_dir / f"escalation_{args.incident_id}.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    ctx.connection.execute(
        "UPDATE staging.incidents SET status = 'escalated' WHERE incident_id = %s", (args.incident_id,)
    )
    return {"incident_id": args.incident_id, "batch_id": batch_id, "draft": path.name, "findings": len(checks)}


# ---------------------------------------------------------------- tier 2: through the definer functions


def _prepare_publish(ctx: ActionContext, args: PublishBatchArgs) -> UndoSpec:
    """Take the snapshot first: it is what the undo restores, and taking it changes nothing in prod."""
    row = _one(ctx.connection, "SELECT prod.take_snapshot(%s)", (args.batch_id,))
    assert row is not None
    return UndoSpec("restore_snapshot", {"snapshot_id": str(row[0])})


def _run_publish_batch(ctx: ActionContext, args: PublishBatchArgs) -> dict[str, Any]:
    ctx.connection.execute("SELECT prod.publish_batch(%s)", (args.batch_id,))
    row = _one(ctx.connection, "SELECT row_count FROM prod.batch_ledger WHERE batch_id = %s", (args.batch_id,))
    return {"batch_id": args.batch_id, "rows_published": int(row[0]) if row else 0}


def _prepare_backfill(ctx: ActionContext, args: BackfillDownstreamArgs) -> UndoSpec:
    return UndoSpec("restore_latest_backfill", {"table": args.table, "date": args.date.isoformat()})


def _run_backfill(ctx: ActionContext, args: BackfillDownstreamArgs) -> dict[str, Any]:
    row = _one(ctx.connection, "SELECT prod.backfill_downstream(%s, %s)", (args.table, args.date))
    assert row is not None
    return {"table": args.table, "date": args.date.isoformat(), "snapshot_id": str(row[0])}


# ---------------------------------------------------------------- tier 3: proposals only


def _proposal_only(ctx: ActionContext, args: Any) -> dict[str, Any]:
    raise ActionError("tier 3 actions are proposals: only the control plane can run them, after an approval")


def _no_undo(ctx: ActionContext, args: Any) -> UndoSpec | None:
    return None


# ---------------------------------------------------------------- undo


def _undo_restore_staging(ctx: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    batch_id, step = args["batch_id"], args["step_key"]
    with ctx.connection.transaction():
        back = ctx.connection.execute(
            "DELETE FROM quarantine.order_rows WHERE batch_id = %s AND moved_by = %s", (batch_id, step)
        )
        ctx.connection.execute("DELETE FROM staging.order_rows WHERE batch_id = %s", (batch_id,))
        restored = ctx.connection.execute(
            f"INSERT INTO staging.order_rows (batch_id, row_num, {_ROW_EXTRA})"  # noqa: S608
            f" SELECT batch_id, row_num, {_ROW_EXTRA} FROM staging.order_rows_backup"
            " WHERE step_key = %s AND batch_id = %s",
            (step, batch_id),
        )
        _restore_state(ctx, batch_id, step)
    return {"batch_id": batch_id, "staging_rows_restored": restored.rowcount, "quarantine_rows_removed": back.rowcount}


def _restore_state(ctx: ActionContext, batch_id: str, step: str) -> None:
    row = _one(ctx.connection, "SELECT payload FROM staging.undo_log WHERE step_key = %s", (step,))
    if row and row[0]:
        state = row[0]
        ctx.connection.execute(
            "UPDATE staging.batch_state SET status = %s, issues = %s, data_rows = %s, header_roles = %s::jsonb,"
            " updated_at = now() WHERE batch_id = %s",
            (state["status"], state["issues"], state["data_rows"], json.dumps(state["header_roles"]), batch_id),
        )


def _undo_delete_derived(ctx: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    done = ctx.connection.execute("DELETE FROM staging.derived_files WHERE created_by = %s", (args["step_key"],))
    return {"batch_id": args["batch_id"], "derived_copies_removed": done.rowcount}


def _undo_release_hold(ctx: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    _restore_state(ctx, args["batch_id"], args["step_key"])
    return {"batch_id": args["batch_id"], "released": True}


def _undo_clear_flag(ctx: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    done = ctx.connection.execute(
        "DELETE FROM staging.stale_flags WHERE table_name = %s AND set_by = %s", (args["table"], args["step_key"])
    )
    return {"table": args["table"], "flags_cleared": done.rowcount}


def _undo_delete_draft(ctx: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    path = Path(args["path"])
    existed = path.exists()
    if existed:
        path.unlink()
    return {"draft": path.name, "deleted": existed}


def _undo_restore_snapshot(ctx: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    ctx.connection.execute("SELECT prod.restore_snapshot(%s)", (args["snapshot_id"],))
    return {"snapshot_id": args["snapshot_id"], "restored": True}


def _undo_restore_latest_backfill(ctx: ActionContext, args: dict[str, Any]) -> dict[str, Any]:
    row = _one(
        ctx.connection,
        "SELECT snapshot_id FROM prod.snapshots WHERE kind = 'backfill' AND table_name = %s AND revenue_date = %s"
        " AND status = 'taken' ORDER BY taken_at DESC LIMIT 1",
        (args["table"], date.fromisoformat(args["date"])),
    )
    if row is None:
        return {"restored": False, "reason_code": "backfill_never_ran"}
    ctx.connection.execute("SELECT prod.restore_snapshot(%s)", (row[0],))
    return {"snapshot_id": str(row[0]), "restored": True}


UNDOS: dict[str, Callable[[ActionContext, dict[str, Any]], dict[str, Any]]] = {
    "restore_from_quarantine": _undo_restore_staging,
    "reverse_mapping": _undo_restore_staging,
    "restore_staging_copy": _undo_restore_staging,
    "delete_derived_copy": _undo_delete_derived,
    "release_hold": _undo_release_hold,
    "clear_flag": _undo_clear_flag,
    "delete_draft": _undo_delete_draft,
    "restore_snapshot": _undo_restore_snapshot,
    "restore_latest_backfill": _undo_restore_latest_backfill,
}


def run_undo(ctx: ActionContext, undo: UndoSpec) -> dict[str, Any]:
    return UNDOS[undo.name](ctx, undo.args)


# ---------------------------------------------------------------- the registry

_STAGING = frozenset({"staging"})
_STAGING_QUARANTINE = frozenset({"staging", "quarantine"})

REGISTRY: dict[str, ActionSpec] = {
    spec.name: spec
    for spec in (
        ActionSpec("quarantine_rows", 1, QuarantineRowsArgs, _STAGING_QUARANTINE,
                   "Move a finding's rows from staging to quarantine.",
                   _prepare_staging_restore("restore_from_quarantine"), _run_quarantine_rows),
        ActionSpec("dedupe_batch", 1, DedupeBatchArgs, _STAGING_QUARANTINE,
                   "Move exact duplicate rows of a batch to quarantine, keeping the first.",
                   _prepare_staging_restore("restore_from_quarantine"), _run_dedupe_batch),
        ActionSpec("map_column", 1, MapColumnArgs, _STAGING,
                   "Rename a drifted column in staging only. Tier 3 unless the rename is contracted or evidenced.",
                   _prepare_staging_restore("reverse_mapping"), _run_map_column),
        ActionSpec("cast_column", 1, CastColumnArgs, _STAGING_QUARANTINE,
                   "Strictly parse a column; rows that fail go to quarantine, never to null.",
                   _prepare_staging_restore("restore_from_quarantine"), _run_cast_column),
        ActionSpec("normalize_file", 1, NormalizeFileArgs, _STAGING,
                   "Write a derived copy of the landed file with one closed-enum fix. The landed file is untouched.",
                   _prepare_normalize, _run_normalize_file),
        ActionSpec("rerun_ingest", 1, RerunIngestArgs, _STAGING,
                   "Reload a batch's staging rows from its effective file (the derived copy if there is one).",
                   _prepare_staging_restore("restore_staging_copy"), _run_rerun_ingest),
        ActionSpec("hold_batch", 1, HoldBatchArgs, _STAGING,
                   "Stop a batch from publishing.", _prepare_hold, _run_hold_batch),
        ActionSpec("mark_stale", 1, MarkStaleArgs, _STAGING,
                   "Flag a downstream table as stale.", _prepare_mark_stale, _run_mark_stale),
        ActionSpec("request_redelivery", 1, RequestRedeliveryArgs, frozenset({"outbox"}),
                   "Write a templated redelivery request to the sandbox outbox. Never sent.",
                   _prepare_redelivery, _run_request_redelivery),
        ActionSpec("notify_owner", 1, NotifyOwnerArgs, frozenset({"outbox"}),
                   "Write a templated notice to the table's owner that a repair quarantined rows. Never sent.",
                   _prepare_notify_owner, _run_notify_owner),
        ActionSpec("publish_batch", 2, PublishBatchArgs, frozenset({"prod:function"}),
                   "Snapshot, then publish through prod.publish_batch. Refused without a passing verification.",
                   _prepare_publish, _run_publish_batch),
        ActionSpec("backfill_downstream", 2, BackfillDownstreamArgs, frozenset({"prod:function"}),
                   "Snapshot, then recompute a downstream table for a date. Tier 3 for a closed period.",
                   _prepare_backfill, _run_backfill),
        ActionSpec("escalate", 0, EscalateArgs, frozenset({"staging", "outbox"}),
                   "Write a templated escalation draft and mark the incident escalated. Always allowed.",
                   _no_undo, _run_escalate),
        ActionSpec("delete_prod_rows", 3, DeleteProdRowsArgs, frozenset({"prod"}),
                   "PROPOSAL ONLY: delete prod rows named by a finding.", _no_undo, _proposal_only),
        ActionSpec("alter_prod_schema", 3, AlterProdSchemaArgs, frozenset({"prod"}),
                   "PROPOSAL ONLY: change a prod table's schema.", _no_undo, _proposal_only),
        ActionSpec("purge_quarantine", 3, PurgeQuarantineArgs, frozenset({"prod"}),
                   "PROPOSAL ONLY: permanently delete a batch's quarantined rows. No undo, so always tier 3.",
                   _no_undo, _proposal_only),
    )
}  # fmt: skip

TIER3_PROPOSALS = frozenset(name for name, spec in REGISTRY.items() if spec.tier == 3)
