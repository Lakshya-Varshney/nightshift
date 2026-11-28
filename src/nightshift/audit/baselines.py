"""Seasonal baselines, learned from published batches only (CLAUDE.md sections 6 and 9).

A batch is compared with the same hour of the same week, never with one flat average, so a
normal Sunday dip or a quiet night is not an incident. Baselines are keyed by hour_of_week
(0..167, Monday 00:00 UTC = 0). Value statistics from only two samples per slot are thin, so
the same metrics are also stored pooled over all hours under hour_of_week -1, for ranges and
for the shape of a column, where an hour-by-hour split would be mostly noise.

Stored per slot: row_count and arrival_minutes (column ''), and for every non-optional catalog
column the metrics from audit/profile.py (null rates, mean, spread, range, distinct ratio, zero
rate; for text, lengths and the share of digits and letters).

Only batches in prod.batch_ledger are used: a batch that was held, quarantined or never
published cannot teach the agent what "normal" is. Writing meta needs a role with write access
to it. ns_agent has none on purpose, so a later publish step will refresh baselines through a
SECURITY DEFINER function; until then seed and the tests call learn_baselines as ns_admin.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

import psycopg

from nightshift.audit.profile import MIN_DISTRIBUTION_ROWS, profile_rows
from nightshift.pipeline.schema import FEED, hour_from_batch_id, hour_of_week

POOLED = -1
"""hour_of_week value for statistics pooled over every hour of the week."""

_TAKE_MIN = {"minimum"}
_TAKE_MAX = {"maximum"}

_PUBLISHED_ROWS = """
SELECT o.batch_id, o.order_id, o.customer_id, o.order_ts::text, o.amount::text, o.shipping_amount::text,
       o.discount_amount::text, o.status, o.channel
FROM prod.orders o JOIN prod.batch_ledger l USING (batch_id)
ORDER BY o.batch_id
"""
_COLUMNS = ("order_id", "customer_id", "order_ts", "amount", "shipping_amount", "discount_amount", "status", "channel")


def _combine(metric: str, values: list[float]) -> float:
    if metric in _TAKE_MIN:
        return min(values)
    if metric in _TAKE_MAX:
        return max(values)
    return sum(values) / len(values)


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]


def learn_baselines(connection: psycopg.Connection, table: str = FEED) -> int:
    """Recompute meta.baselines for `table` from the published batches. Returns rows written."""
    by_batch: dict[str, list[dict[str, str | None]]] = defaultdict(list)
    for batch_id, *values in connection.execute(_PUBLISHED_ROWS).fetchall():  # type: ignore[arg-type]
        by_batch[batch_id].append(dict(zip(_COLUMNS, values, strict=True)))
    arrivals = dict(
        connection.execute(
            "SELECT r.batch_id, r.received_at FROM raw.file_receipts r JOIN prod.batch_ledger l USING (batch_id)"
        ).fetchall()
    )

    # (hour_of_week, column, metric) -> one value per contributing batch
    samples: dict[tuple[int, str, str], list[float]] = defaultdict(list)
    for batch_id, rows in by_batch.items():
        hour = hour_from_batch_id(batch_id)
        if hour is None or not rows:
            continue
        profile = profile_rows(rows)
        slot = hour_of_week(hour)
        measured: list[tuple[str, str, float]] = [("", "row_count", float(profile.row_count))]
        if batch_id in arrivals:
            late = arrivals[batch_id] - (hour + timedelta(hours=1))
            measured.append(("", "arrival_minutes", round(late.total_seconds() / 60, 3)))
        for column, metrics in profile.columns.items():
            measured.extend((column, metric, value) for metric, value in metrics.items())
        for column, metric, value in measured:
            samples[(slot, column, metric)].append(value)
            if metric == "distinct_ratio" and profile.row_count < MIN_DISTRIBUTION_ROWS:
                continue
            samples[(POOLED, column, metric)].append(value)

    written: list[tuple[str, int, str, str, float, int]] = []
    for (slot, column, metric), values in sorted(samples.items()):
        written.append((table, slot, column, metric, _combine(metric, values), len(values)))
    arrival_values = samples.get((POOLED, "", "arrival_minutes"), [])
    if arrival_values:
        written.append(
            (table, POOLED, "", "arrival_minutes_p95", _percentile(arrival_values, 0.95), len(arrival_values))
        )
        written.append((table, POOLED, "", "arrival_minutes_max", max(arrival_values), len(arrival_values)))

    with connection.transaction():
        connection.execute("DELETE FROM meta.baselines WHERE table_name = %s", (table,))
        with connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO meta.baselines (table_name, hour_of_week, column_name, metric, value, samples)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                written,
            )
    return len(written)


@dataclass(frozen=True)
class Baseline:
    """What normal looks like for one hour of the week."""

    hour_of_week: int
    slot: dict[str, dict[str, float]] = field(default_factory=dict)
    """column ('' for batch-level) -> metric -> value, for this hour of the week."""
    pooled: dict[str, dict[str, float]] = field(default_factory=dict)
    """The same, pooled over every hour of the week."""
    slot_samples: int = 0

    def batch(self, metric: str) -> float | None:
        return self.slot.get("", {}).get(metric)

    def pooled_batch(self, metric: str) -> float | None:
        return self.pooled.get("", {}).get(metric)

    def column(self, column: str, metric: str) -> float | None:
        return self.slot.get(column, {}).get(metric)

    def pooled_column(self, column: str, metric: str) -> float | None:
        return self.pooled.get(column, {}).get(metric)


def load_baseline(connection: psycopg.Connection, slot: int, table: str = FEED) -> Baseline | None:
    """The baseline for an hour of the week, or None if nothing has been learned."""
    rows = connection.execute(
        "SELECT hour_of_week, column_name, metric, value, samples FROM meta.baselines"
        " WHERE table_name = %s AND hour_of_week IN (%s, %s)",
        (table, slot, POOLED),
    ).fetchall()
    if not rows:
        return None
    slot_values: dict[str, dict[str, float]] = defaultdict(dict)
    pooled_values: dict[str, dict[str, float]] = defaultdict(dict)
    slot_samples = 0
    for hour, column, metric, value, count in rows:
        (pooled_values if hour == POOLED else slot_values)[column][metric] = float(value)
        if hour != POOLED and metric == "row_count":
            slot_samples = int(count)
    return Baseline(slot, dict(slot_values), dict(pooled_values), slot_samples)
