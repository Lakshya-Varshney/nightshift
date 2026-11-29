"""Findings: what the auditor reports, and the row sets that actions refer to by id.

A Finding holds only numbers, enums and catalog identifiers (contracts.Finding). Cell text from a
file never gets in: a column that is not in the catalog is called col_N, and metrics are
validated here to be plain numbers, booleans or short identifiers.

The id is a hash of the batch, the check and the column, so the same problem found twice gets
the same id. That is what lets a plan, a replay and a cassette refer to "finding f_3a9c..."
and mean the same rows every time.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from nightshift.contracts import Finding, Severity

CHECKS: dict[str, str] = {
    # file level: run on the immutable bytes in raw.file_receipts
    "file_empty": "The file has no data rows (zero bytes, blank, or a header and nothing else).",
    "file_utf8_bom": "A UTF-8 byte-order mark sits in front of the first column name.",
    "file_truncated": "The file does not end with a newline: it was cut off.",
    "file_ragged_rows": "Some rows have a different number of fields from the header.",
    "file_bad_delimiter": "Fields are separated by something other than a comma.",
    "file_encoding": "The bytes are not UTF-8 text (another encoding, UTF-16 or NUL bytes).",
    "file_unbalanced_quote": "A quote is opened and never closed.",
    "file_unrecognized": "The file name matches no catalogued batch pattern.",
    "stale_reupload": "The file's SHA-256 equals a batch that was already published under another name.",
    "closed_period": "The batch is for a day past the provisional window: publishing it would change closed revenue.",
    # schema
    "schema_contracted_rename": "A column arrives under an alias the upstream team agreed in advance.",
    "schema_missing_column": "A required catalog column is absent from the file.",
    "schema_unknown_column": "A column that is not in the catalog and not an agreed alias.",
    "unexpected_category_values": "Values outside a column's closed set of allowed values.",
    # values
    "type_cast_failure": "Values that do not parse as the column's catalog type.",
    "null_rate_spike": "A required column has far more nulls than its baseline.",
    "sentinel_values": "Placeholder values such as -999 or 1970-01-01.",
    "duplicate_keys": "The same order_id appears more than once in the batch.",
    "keys_already_published": "Rows whose order_id is already in prod.orders.",
    "unknown_reference": "Orders for a customer_id that is not in prod.customers.",
    "timestamps_outside_hour": "Order timestamps fall outside the batch's UTC hour.",
    "value_scale_shift": "A numeric column's mean is far from its baseline (a unit or scale change).",
    "distribution_shift": "A numeric column's shape (distinct values) changed against its baseline.",
    "column_swap_suspected": "Two columns each look like the other's baseline.",
    "row_count_anomaly": "The row count is far from the same hour of the week.",
    "formula_injection": "A text cell starts with = + - or @, so a spreadsheet would run it as a formula.",
    # time
    "batch_overdue": "No file arrived by the deadline learned from past arrival times.",
}
"""Every check the auditor can raise. Check names are the vocabulary of the whole system."""

_SAFE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
Metric = int | float | str | bool


@dataclass(frozen=True)
class Draft:
    """A finding before it is numbered: the check, where, how bad, numbers, and which rows."""

    check: str
    severity: Severity
    column: str | None = None
    metrics: Mapping[str, Metric] = field(default_factory=dict)
    rows: Sequence[int] = ()
    row_count: int | None = None
    """Rows affected, when that is not simply len(rows) (for a finding with no row set)."""


@dataclass(frozen=True)
class AuditResult:
    batch_id: str
    findings: list[Finding]
    row_sets: dict[str, tuple[int, ...]]
    """finding_id -> the row numbers of that finding in the batch."""

    @property
    def checks(self) -> set[str]:
        return {finding.check for finding in self.findings}


def finding_id(batch_id: str, check: str, column: str | None) -> str:
    digest = hashlib.sha256(f"{batch_id}|{check}|{column or ''}".encode()).hexdigest()
    return f"f_{digest[:16]}"


def _clean_metric(name: str, value: Metric) -> Metric:
    if isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return round(value, 6)
    if _SAFE_NAME.match(value):
        return value
    raise ValueError(f"metric {name!r} would carry text that is not a plain identifier")


def make_finding(batch_id: str, draft: Draft) -> tuple[Finding, tuple[int, ...]]:
    if draft.check not in CHECKS:
        raise ValueError(f"unknown check {draft.check!r}")
    if draft.column is not None and not _SAFE_NAME.match(draft.column):
        raise ValueError("a finding's column must be a catalog identifier or col_N")
    rows = tuple(sorted(set(draft.rows)))
    finding = Finding(
        id=finding_id(batch_id, draft.check, draft.column),
        check=draft.check,
        column=draft.column,
        severity=draft.severity,
        metrics={name: _clean_metric(name, value) for name, value in draft.metrics.items()},
        row_count=draft.row_count if draft.row_count is not None else len(rows),
    )
    return finding, rows
