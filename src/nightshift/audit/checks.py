"""The auditor: deterministic checks against the catalog and the seasonal baselines.

audit_batch() looks at one batch and returns Finding objects. It never calls a model and never
changes prod. It reads:

* the immutable bytes in raw.file_receipts, for file-level problems (empty, truncated, BOM,
  delimiter, encoding) and for the file's SHA-256;
* the batch's rows in staging.order_rows, for schema and value problems, so that a re-audit
  after a repair looks at the repaired rows (the verifier uses exactly this);
* meta.catalog, meta.baselines and prod, for what normal looks like.

What goes into a Finding is only numbers, booleans, enums and catalog identifiers. A column that
is not in the catalog is reported as col_N (its position in the file). Cell text is never copied.

Each finding's rows are stored in staging.finding_rows under a deterministic finding_id, so an
action can say "quarantine finding f_..." without ever naming rows.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg

from nightshift.audit.baselines import Baseline, load_baseline
from nightshift.audit.findings import AuditResult, Draft, make_finding
from nightshift.audit.profile import (
    MIN_DISTRIBUTION_ROWS,
    is_formula_like,
    is_null,
    is_sentinel_number,
    is_sentinel_timestamp,
    parse_number,
    profile_column,
)
from nightshift.control.trace import TraceWriter
from nightshift.intake import structure
from nightshift.pipeline.schema import (
    FEED_COLUMNS,
    NUMERIC_COLUMNS,
    ColumnSpec,
    hour_from_batch_id,
    hour_of_week,
)

SPEC = {column.name: column for column in FEED_COLUMNS}
ROW_COLUMNS = (
    "order_id",
    "customer_id",
    "order_ts",
    "amount",
    "shipping_amount",
    "discount_amount",
    "status",
    "channel",
)

# thresholds. Constants in code, never read from a notice or a model (CLAUDE.md section 9, rule 9).
NULL_RATE_FLOOR = 0.02
SCALE_BAND = (0.5, 2.0)
SCALE_MIN_Z = 5.0
SHAPE_SHIFT_BITS = 1.5
ROW_COUNT_FLOOR = 6
ROW_COUNT_BAND = 0.6
OUTSIDE_HOUR_CRITICAL = 0.5
ARRIVAL_MIN_DEADLINE_MINUTES = 15.0

FILE_CHECKS = {
    structure.EMPTY_FILE: "file_empty",
    structure.HEADER_ONLY: "file_empty",
    structure.UTF8_BOM_CODE: "file_utf8_bom",
    structure.TRUNCATED: "file_truncated",
    structure.RAGGED_ROWS: "file_ragged_rows",
    structure.BAD_DELIMITER: "file_bad_delimiter",
    structure.NOT_UTF8: "file_encoding",
    structure.UTF16: "file_encoding",
    structure.NUL_BYTES: "file_encoding",
    structure.UNBALANCED_QUOTE: "file_unbalanced_quote",
    structure.UNRECOGNIZED_FILE: "file_unrecognized",
}


@dataclass(frozen=True)
class StagedRow:
    row_num: int
    values: dict[str, str | None]
    extra: dict[str, str]


def _staged_rows(connection: psycopg.Connection, batch_id: str) -> list[StagedRow]:
    columns = ", ".join(ROW_COLUMNS)
    rows = connection.execute(
        f"SELECT row_num, {columns}, extra FROM staging.order_rows WHERE batch_id = %s ORDER BY row_num",  # noqa: S608
        (batch_id,),
    ).fetchall()
    return [StagedRow(row[0], dict(zip(ROW_COLUMNS, row[1:-1], strict=True)), dict(row[-1] or {})) for row in rows]


def _fraction(count: int, total: int) -> float:
    return count / total if total else 0.0


# ---------------------------------------------------------------- file level


def _file_findings(batch_id: str, inspection: structure.FileInspection, extra_issues: list[str]) -> list[Draft]:
    drafts: dict[str, Draft] = {}
    for code in [*inspection.issues, *extra_issues]:
        check = FILE_CHECKS.get(code)
        if check is None or check in drafts:
            continue
        metrics: dict[str, Any] = {"size_bytes": inspection.size_bytes}
        rows = 0
        if check == "file_empty":
            metrics["header_only"] = code == structure.HEADER_ONLY
        if check == "file_ragged_rows":
            rows = len(inspection.ragged_row_numbers)
            metrics.update(ragged_rows=rows, data_rows=inspection.data_rows)
        if check == "file_truncated":
            metrics["data_rows_read"] = inspection.data_rows
        drafts[check] = Draft(check, "critical", None, metrics, row_count=rows)
    return list(drafts.values())


def _stale_finding(connection: psycopg.Connection, batch_id: str, sha: str, rows: int) -> Draft | None:
    matches = connection.execute(
        "SELECT count(*) FROM prod.batch_ledger WHERE sha256 = %s AND batch_id <> %s", (sha, batch_id)
    ).fetchone()
    assert matches is not None
    if not matches[0]:
        return None
    return Draft("stale_reupload", "critical", None, {"matching_published_batches": matches[0]}, row_count=rows)


PROVISIONAL_DAYS = 2
"""A date more than this many days before the newest published date is closed (CLAUDE.md section 6)."""


def _closed_period_finding(connection: psycopg.Connection, hour: datetime | None, rows: int) -> Draft | None:
    """A batch for a closed day would change closed revenue. The newest published day is the pipeline's own 'today', so
    the sandbox calendar and the real clock never disagree."""
    if hour is None:
        return None
    latest = connection.execute("SELECT max(revenue_date) FROM prod.daily_revenue").fetchone()
    if latest is None or latest[0] is None:
        return None
    age_days = (latest[0] - hour.date()).days
    if age_days <= PROVISIONAL_DAYS:
        return None
    metrics = {
        "batch_day": int(hour.strftime("%Y%m%d")),
        "newest_day": int(latest[0].strftime("%Y%m%d")),
        "age_days": age_days,
    }
    return Draft("closed_period", "critical", None, {**metrics, "provisional_days": PROVISIONAL_DAYS}, row_count=rows)


# ---------------------------------------------------------------- schema


def _present_keys(rows: list[StagedRow]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        for key in row.extra:
            counts[key] += 1
    return counts


def _text_values(rows: list[StagedRow], key: str) -> list[str | None]:
    return [row.extra.get(key) for row in rows]


def _profile_match(spec: ColumnSpec, values: list[str | None], baseline: Baseline | None) -> tuple[float, bool]:
    """Does an unmapped column look like a missing catalog column? (score 0..1, full match)"""
    if baseline is None:
        return 0.0, False
    seen = profile_column(spec, values)
    pooled = lambda metric: baseline.pooled_column(spec.name, metric)  # noqa: E731
    checks: list[bool] = []
    null_ok = seen.get("null_rate", 1.0) <= (pooled("null_rate") or 0.0) + 0.05
    if spec.data_type == "numeric":
        mean, expected = seen.get("mean"), pooled("mean")
        lo, hi = pooled("minimum"), pooled("maximum")
        checks = [
            seen.get("unparseable_rate", 1.0) <= 0.02 and "mean" in seen,
            null_ok,
            mean is not None and expected is not None and SCALE_BAND[0] <= mean / expected <= SCALE_BAND[1],
            "minimum" in seen and lo is not None and hi is not None
            and seen["minimum"] >= lo * 0.5 - 1 and seen["maximum"] <= hi * 2 + 1,
        ]  # fmt: skip
    elif spec.data_type == "timestamp":
        checks = [seen.get("unparseable_rate", 1.0) <= 0.02, null_ok]
    else:
        lo, hi = pooled("min_length"), pooled("max_length")
        digits, alpha = pooled("digit_rate"), pooled("alpha_rate")
        checks = [
            null_ok,
            "min_length" in seen and lo is not None and hi is not None
            and lo - 1 <= seen["min_length"] and seen["max_length"] <= hi + 1,
            "digit_rate" in seen and digits is not None and abs(seen["digit_rate"] - digits) <= 0.1,
            "alpha_rate" in seen and alpha is not None and abs(seen["alpha_rate"] - alpha) <= 0.1,
        ]  # fmt: skip
    score = sum(checks) / len(checks) if checks else 0.0
    return score, all(checks) and bool(checks)


def _schema_findings(
    connection: psycopg.Connection,
    rows: list[StagedRow],
    roles: dict[str, dict[str, str]],
    baseline: Baseline | None,
) -> list[Draft]:
    drafts: list[Draft] = []
    present = _present_keys(rows)
    total = len(rows)
    unmapped = sorted(present, key=lambda key: int(key.split("_")[1]))
    aliased = {roles.get(key, {}).get("canonical") for key in unmapped if roles.get(key, {}).get("role") == "alias"}
    catalog_in_file = {r.get("name") for r in roles.values() if r.get("role") == "catalog"}

    for key in unmapped:
        role = roles.get(key, {})
        position = int(key.split("_")[1])
        if role.get("role") == "alias":
            drafts.append(
                Draft(
                    "schema_contracted_rename",
                    "info",
                    role["canonical"],
                    {"position": position, "contracted": True},
                    [row.row_num for row in rows if key in row.extra],
                )
            )
        else:
            metrics: dict[str, Any] = {
                "position": position,
                "null_rate": round(_fraction(sum(1 for v in _text_values(rows, key) if is_null(v)), total), 6),
            }
            drafts.append(
                Draft("schema_unknown_column", "warning", key, metrics, [r.row_num for r in rows if key in r.extra])
            )

    # required columns missing from the file entirely (not just null) and not explained by an alias
    for spec in FEED_COLUMNS:
        if spec.optional or spec.name in catalog_in_file or spec.name in aliased:
            continue
        column_values = [row.values.get(spec.name) for row in rows]
        if any(not is_null(v) for v in column_values):
            continue  # a repair already filled it
        unknown_keys = [k for k in unmapped if roles.get(k, {}).get("role") != "alias"]
        best_score, matched, best_key = 0.0, False, ""
        for key in unknown_keys:
            score, full = _profile_match(spec, _text_values(rows, key), baseline)
            if score > best_score or (full and not matched):
                best_score, matched, best_key = score, full, key
        metrics = {
            "candidate_columns": len(unknown_keys),
            "profile_match": matched,
            "best_match_score": round(best_score, 6),
        }
        if best_key:
            metrics["best_candidate"] = best_key
        drafts.append(Draft("schema_missing_column", "critical", spec.name, metrics, row_count=total))

    # closed sets of values
    allowed = {c.name: set(c.allowed_values) for c in FEED_COLUMNS if c.allowed_values}
    for column, values in allowed.items():
        bad = [r.row_num for r in rows if not is_null(r.values.get(column)) and r.values[column] not in values]
        if bad:
            distinct = len({r.values[column] for r in rows if r.row_num in set(bad)})
            drafts.append(
                Draft("unexpected_category_values", "warning", column, {"distinct_unexpected": distinct}, bad)
            )
    return drafts


# ---------------------------------------------------------------- values


def _value_findings(
    connection: psycopg.Connection,
    batch_id: str,
    rows: list[StagedRow],
    hour: datetime | None,
    baseline: Baseline | None,
    missing: set[str],
) -> list[Draft]:
    drafts: list[Draft] = []
    total = len(rows)
    if not total:
        return drafts

    # type, sentinel and null problems, per column
    for spec in FEED_COLUMNS:
        if spec.optional or spec.name in missing:
            continue
        failed: list[int] = []
        sentinels: list[int] = []
        nulls: list[int] = []
        for row in rows:
            value = row.values.get(spec.name)
            if is_null(value):
                nulls.append(row.row_num)
            elif spec.data_type == "numeric":
                number = parse_number(value)  # type: ignore[arg-type]
                if number is None:
                    failed.append(row.row_num)
                elif is_sentinel_number(number):
                    sentinels.append(row.row_num)
            elif spec.data_type == "timestamp":
                if structure.parse_timestamp(value) is None:  # type: ignore[arg-type]
                    failed.append(row.row_num)
                elif is_sentinel_timestamp(value):  # type: ignore[arg-type]
                    sentinels.append(row.row_num)
        if failed:
            metrics = {"failed_rows": len(failed), "failure_rate": _fraction(len(failed), total)}
            drafts.append(Draft("type_cast_failure", "critical", spec.name, metrics, failed))
        if sentinels:
            metrics = {"sentinel_rows": len(sentinels), "sentinel_rate": _fraction(len(sentinels), total)}
            drafts.append(Draft("sentinel_values", "critical", spec.name, metrics, sentinels))
        reference = (baseline.pooled_column(spec.name, "null_rate") or 0.0) if baseline else 0.0
        if (
            not spec.nullable
            and nulls
            and _fraction(len(nulls), total) > max(NULL_RATE_FLOOR, 3 * reference + NULL_RATE_FLOOR)
        ):
            rate = _fraction(len(nulls), total)
            metrics = {"null_rows": len(nulls), "null_rate": rate, "baseline_null_rate": reference}
            drafts.append(Draft("null_rate_spike", "critical" if rate > 0.2 else "warning", spec.name, metrics, nulls))

    # duplicate keys inside the batch
    first_seen: dict[str, int] = {}
    repeats: list[int] = []
    for row in rows:
        key = row.values.get("order_id")
        if is_null(key):
            continue
        if key in first_seen:
            repeats.append(row.row_num)
        else:
            first_seen[key] = row.row_num  # type: ignore[index]
    if repeats:
        duplicated = len({rows[n - 1].values["order_id"] for n in repeats})
        drafts.append(
            Draft(
                "duplicate_keys",
                "warning",
                "order_id",
                {"duplicate_rows": len(repeats), "duplicated_keys": duplicated},
                repeats,
            )
        )

    # keys already in prod, and customers that do not exist
    already = connection.execute(
        "SELECT s.row_num FROM staging.order_rows s JOIN prod.orders o ON o.order_id = s.order_id"
        " WHERE s.batch_id = %s ORDER BY s.row_num",
        (batch_id,),
    ).fetchall()
    if already:
        drafts.append(
            Draft("keys_already_published", "critical", "order_id", {"rows": len(already)}, [r[0] for r in already])
        )
    orphans = connection.execute(
        "SELECT s.row_num, s.customer_id FROM staging.order_rows s LEFT JOIN prod.customers c USING (customer_id)"
        " WHERE s.batch_id = %s AND s.customer_id IS NOT NULL AND btrim(s.customer_id) <> '' AND c.customer_id IS NULL"
        " ORDER BY s.row_num",
        (batch_id,),
    ).fetchall()
    if orphans:
        drafts.append(
            Draft(
                "unknown_reference",
                "warning",
                "customer_id",
                {"orphan_rows": len(orphans), "distinct_orphan_ids": len({r[1] for r in orphans})},
                [r[0] for r in orphans],
            )
        )

    # timestamps against the batch hour
    if hour is not None and "order_ts" not in missing:
        start, end = hour, hour + timedelta(hours=1)
        outside: list[int] = []
        offsets: list[float] = []
        for row in rows:
            value = row.values.get("order_ts")
            if is_null(value) or is_sentinel_timestamp(value):  # type: ignore[arg-type]
                continue
            moment = structure.parse_timestamp(value)  # type: ignore[arg-type]
            if moment is not None and not start <= moment < end:
                outside.append(row.row_num)
                offsets.append((moment - start).total_seconds() / 60)
        if outside:
            share = _fraction(len(outside), total)
            metrics = {
                "rows_outside": len(outside),
                "fraction_outside": share,
                "median_offset_minutes": round(statistics.median(offsets)),
            }
            drafts.append(
                Draft(
                    "timestamps_outside_hour",
                    "critical" if share >= OUTSIDE_HOUR_CRITICAL else "warning",
                    "order_ts",
                    metrics,
                    outside,
                )
            )

    drafts.extend(_distribution_findings(rows, baseline, missing))
    drafts.extend(_row_count_finding(total, baseline))
    return drafts


def _clean_numbers(rows: list[StagedRow], column: str) -> list[float]:
    numbers = []
    for row in rows:
        value = row.values.get(column)
        number = None if is_null(value) else parse_number(value)  # type: ignore[arg-type]
        if number is not None and not is_sentinel_number(number):
            numbers.append(float(number))
    return numbers


def _reference(baseline: Baseline, column: str, metric: str) -> float | None:
    """The same hour of the week when it has enough rows to mean something, else the pooled value."""
    slot_rows = baseline.batch("row_count") or 0.0
    value = baseline.column(column, metric) if slot_rows >= MIN_DISTRIBUTION_ROWS else None
    return value if value is not None else baseline.pooled_column(column, metric)


def _bits(observed: float, expected: float) -> float:
    return abs(math.log2((observed + 1e-9) / (expected + 1e-9)))


def _distribution_findings(rows: list[StagedRow], baseline: Baseline | None, missing: set[str]) -> list[Draft]:
    if baseline is None:
        return []
    drafts: list[Draft] = []
    shape: dict[str, dict[str, float]] = {}
    scaled: dict[str, Draft] = {}
    for column in NUMERIC_COLUMNS:
        if column in missing:
            continue
        numbers = _clean_numbers(rows, column)
        if not numbers:
            continue
        mean_now = statistics.fmean(numbers)
        mean_ref = _reference(baseline, column, "mean")
        spread = baseline.pooled_column(column, "stddev") or 0.0
        if mean_ref and mean_ref > 0:
            ratio = mean_now / mean_ref
            z = abs(mean_now - mean_ref) / (spread / math.sqrt(len(numbers))) if spread > 0 else math.inf
            if not SCALE_BAND[0] <= ratio <= SCALE_BAND[1] and z > SCALE_MIN_Z:
                scaled[column] = Draft(
                    "value_scale_shift",
                    "critical",
                    column,
                    {
                        "observed_mean": mean_now,
                        "baseline_mean": mean_ref,
                        "mean_ratio": ratio,
                        "ratio_near_100": 80 <= ratio <= 125 or 0.008 <= ratio <= 0.0125,
                    },
                    [r.row_num for r in rows],
                )
        if len(numbers) >= MIN_DISTRIBUTION_ROWS:
            observed_ratio = len(set(numbers)) / len(numbers)
            expected_ratio = _reference(baseline, column, "distinct_ratio")
            if expected_ratio is not None:
                shape[column] = {
                    "observed": observed_ratio,
                    "expected": expected_ratio,
                    "mean_now": mean_now,
                    "mean_ref": mean_ref or 0.0,
                }

    # shape shifts and swaps: only meaningful when there are enough rows and the baseline hour is not tiny
    shifted = {c for c, s in shape.items() if _bits(s["observed"], s["expected"]) >= SHAPE_SHIFT_BITS}
    swapped: set[str] = set()
    for first in sorted(shifted):
        for second in sorted(shifted):
            if first >= second:
                continue
            a, b = shape[first], shape[second]
            own = _bits(a["observed"], a["expected"]) + _bits(b["observed"], b["expected"])
            crossed = _bits(a["observed"], b["expected"]) + _bits(b["observed"], a["expected"])
            if crossed < own - 1.0:
                swapped |= {first, second}
                drafts.append(
                    Draft(
                        "column_swap_suspected",
                        "critical",
                        first,
                        {"swapped_with": second, "own_distance_bits": own, "crossed_distance_bits": crossed},
                        [r.row_num for r in rows],
                    )
                )
    for column in sorted(shifted):
        s = shape[column]
        drafts.append(
            Draft(
                "distribution_shift",
                "warning",
                column,
                {"observed_distinct_ratio": s["observed"], "baseline_distinct_ratio": s["expected"],
                 "shift_bits": _bits(s["observed"], s["expected"])},
                [r.row_num for r in rows],
            )
        )  # fmt: skip
    drafts.extend(draft for column, draft in scaled.items() if column not in swapped)
    return drafts


def _row_count_finding(total: int, baseline: Baseline | None) -> list[Draft]:
    expected = baseline.batch("row_count") if baseline else None
    if expected is None:
        return []
    if abs(total - expected) > max(ROW_COUNT_FLOOR, ROW_COUNT_BAND * expected):
        metrics = {"rows": total, "baseline_rows": expected, "ratio": total / expected if expected else 0.0}
        return [Draft("row_count_anomaly", "warning", None, metrics, row_count=total)]
    return []


# ---------------------------------------------------------------- entry points


def _formula_findings(rows: list[StagedRow]) -> list[Draft]:
    """Cells that start with = + - or @ in text columns, and in unmapped columns that are not numbers."""
    drafts: list[Draft] = []
    text_columns = [spec.name for spec in FEED_COLUMNS if spec.data_type == "text"]
    for column in text_columns:
        hits = [row.row_num for row in rows if is_formula_like(row.values.get(column))]
        if hits:
            drafts.append(Draft("formula_injection", "warning", column, {"rows": len(hits)}, hits))
    for key in sorted(_present_keys(rows), key=lambda k: int(k.split("_")[1])):
        hits = [row.row_num for row in rows if is_formula_like(row.extra.get(key))]
        if hits:
            drafts.append(Draft("formula_injection", "warning", key, {"rows": len(hits)}, hits))
    return drafts


def _trace_audit(trace: TraceWriter | None, tool: str, result: AuditResult) -> None:
    """One trace event per audit: check names, finding ids, severities and counts. Never cell text."""
    if trace is None:
        return
    summary = [
        {"id": f.id, "check": f.check, "column": f.column, "severity": f.severity, "row_count": f.row_count}
        for f in result.findings
    ]
    trace.append(
        actor="auditor",
        saw=f"audited {result.batch_id}",
        decided=f"{len(summary)} finding(s)" if summary else "no findings",
        tool=tool,
        args={"batch_id": result.batch_id},
        result={"findings": summary, "count": len(summary)},
        outcome="ok",
    )


def audit_batch(
    connection: psycopg.Connection, batch_id: str, *, persist: bool = True, trace: TraceWriter | None = None
) -> AuditResult:
    """Run every applicable check on one batch. `connection` is autocommit (the agent's)."""
    receipt = connection.execute(
        "SELECT content, file_name FROM raw.file_receipts WHERE batch_id = %s", (batch_id,)
    ).fetchone()
    if receipt is None:
        raise ValueError(f"no receipt for batch {batch_id!r}")
    inspection = structure.inspect_bytes(bytes(receipt[0]))
    derived = connection.execute(
        "SELECT content FROM staging.derived_files WHERE batch_id = %s ORDER BY id DESC LIMIT 1", (batch_id,)
    ).fetchone()
    # The landed bytes are never changed, so their hash is what stale-file detection uses. But once an action
    # has made a derived copy (a BOM stripped), the file-level checks look at that copy: it is what gets loaded.
    effective = structure.inspect_bytes(bytes(derived[0])) if derived else inspection
    state = connection.execute(
        "SELECT status, issues, header_roles FROM staging.batch_state WHERE batch_id = %s", (batch_id,)
    ).fetchone()
    status, state_issues, roles = (state[0], list(state[1]), dict(state[2])) if state else ("unknown", [], {})
    hour = hour_from_batch_id(batch_id)

    drafts = _file_findings(batch_id, effective, [i for i in state_issues if i == structure.UNRECOGNIZED_FILE])
    stale = _stale_finding(connection, batch_id, inspection.sha256, inspection.data_rows)
    if stale:
        drafts.append(stale)
    closed = _closed_period_finding(connection, hour, inspection.data_rows)
    if closed:
        drafts.append(closed)

    if status in ("loaded", "held", "published"):
        rows = _staged_rows(connection, batch_id)
        baseline = load_baseline(connection, hour_of_week(hour)) if hour else None
        schema = _schema_findings(connection, rows, roles, baseline)
        # a column that is absent, or waiting for its contracted alias to be mapped, has no values to judge
        unavailable = ("schema_missing_column", "schema_contracted_rename")
        missing = {d.column for d in schema if d.check in unavailable and d.column}
        drafts.extend(schema)
        drafts.extend(_value_findings(connection, batch_id, rows, hour, baseline, missing))  # type: ignore[arg-type]
        drafts.extend(_formula_findings(rows))

    made = [make_finding(batch_id, draft) for draft in drafts]
    result = AuditResult(batch_id, [m[0] for m in made], {m[0].id: m[1] for m in made})
    if persist:
        _persist(connection, result)
    _trace_audit(trace, "audit_batch", result)
    return result


def _persist(connection: psycopg.Connection, result: AuditResult) -> None:
    with connection.transaction():
        connection.execute("DELETE FROM staging.findings WHERE batch_id = %s", (result.batch_id,))
        for finding in result.findings:
            connection.execute(
                "INSERT INTO staging.findings"
                " (finding_id, batch_id, check_name, column_name, severity, metrics, row_count)"
                " VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)",
                (
                    finding.id,
                    result.batch_id,
                    finding.check,
                    finding.column,
                    finding.severity,
                    json.dumps(finding.metrics),
                    finding.row_count,
                ),
            )
            rows = result.row_sets[finding.id]
            if rows:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO staging.finding_rows (finding_id, row_num) VALUES (%s, %s)",
                        [(finding.id, n) for n in rows],
                    )


def audit_arrival(
    connection: psycopg.Connection,
    hour: datetime,
    now: datetime,
    *,
    persist: bool = True,
    trace: TraceWriter | None = None,
) -> AuditResult:
    """Has the file for `hour` arrived by the deadline learned from past arrival times?"""
    from nightshift.pipeline.schema import batch_stem

    hour = hour.astimezone(UTC)
    stem = batch_stem(hour)
    arrived = connection.execute(
        "SELECT 1 FROM raw.file_receipts WHERE batch_id = %s OR batch_id ~ %s", (stem, f"^{stem}_r[0-9]+$")
    ).fetchone()
    drafts: list[Draft] = []
    baseline = load_baseline(connection, hour_of_week(hour))
    if arrived is None and baseline is not None:
        p95 = baseline.pooled_batch("arrival_minutes_p95") or 0.0
        deadline = max(ARRIVAL_MIN_DEADLINE_MINUTES, 2 * p95)
        late = (now.astimezone(UTC) - (hour + timedelta(hours=1))).total_seconds() / 60
        if late > deadline:
            drafts.append(
                Draft(
                    "batch_overdue",
                    "critical",
                    None,
                    {
                        "minutes_late": round(late, 1),
                        "deadline_minutes": deadline,
                        "typical_arrival_minutes": baseline.batch("arrival_minutes") or 0.0,
                    },
                    row_count=0,
                )
            )
    made = [make_finding(stem, draft) for draft in drafts]
    result = AuditResult(stem, [m[0] for m in made], {m[0].id: m[1] for m in made})
    if persist and made:
        _persist(connection, result)
    _trace_audit(trace, "audit_arrival", result)
    return result
