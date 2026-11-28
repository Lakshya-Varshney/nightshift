"""Column profiles: the numbers the baselines learn and the auditor compares.

One pure function turns a batch's rows into a profile. The baseline learner runs it on
published batches and the auditor runs it on a candidate batch, so "what a normal batch looks
like" and "what this batch looks like" are measured by exactly the same code.

Values are read strictly. A number must look like -12.50 and nothing else: no currency sign,
no thousands separator, no exponent. A value that does not parse is counted as unparseable,
never coerced and never turned into a null. Sentinels (-999, 1970-01-01 and friends) and
nulls are left out of the value statistics, so a few bad rows cannot hide, or fake, a shift.
Everything returned is a number: no cell text is ever kept.
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from nightshift.pipeline.schema import FEED_COLUMNS, ColumnSpec

NUMBER_PATTERN = re.compile(r"-?[0-9]{1,12}(\.[0-9]{1,4})?")
"""ASCII digits only (the regex class for digits would accept full-width ones), matched against the whole value."""
MIN_DISTRIBUTION_ROWS = 15
"""Below this many rows, ratios such as distinct_ratio are mostly noise (3 rows, 3 distinct is 1.0), so the
auditor skips distribution checks and the pooled baseline ignores such batches for those ratios."""
SENTINEL_NUMBERS = frozenset(Decimal(v) for v in ("-999", "-9999", "9999", "99999"))
SENTINEL_TIMESTAMP_PREFIXES = ("1970-01-01", "1900-01-01", "0001-01-01", "9999-12-31")

Value = str | None
Row = Mapping[str, Value]


def is_null(value: Value) -> bool:
    return value is None or not value.strip()


def parse_number(value: str) -> Decimal | None:
    """A strict decimal, or None. "$1,234.56", "1e3" and " 5" are all None."""
    return Decimal(value) if NUMBER_PATTERN.fullmatch(value) else None


FORMULA_PREFIXES = ("=", "+", "-", "@")
_CELL_PADDING = "\t\r\n "


def is_formula_like(value: str | None) -> bool:
    """A text cell a spreadsheet would run as a formula: it starts with = + - or @ (CLAUDE.md 12a).

    Only for text columns. A negative number such as -999 is a number, so a value that parses as one
    is never formula-like, and numeric columns are never asked."""
    if value is None:
        return False
    stripped = value.lstrip(_CELL_PADDING)
    if not stripped.startswith(FORMULA_PREFIXES):
        return False
    return parse_number(stripped.rstrip()) is None


def is_sentinel_number(number: Decimal) -> bool:
    return number in SENTINEL_NUMBERS


def is_sentinel_timestamp(value: str) -> bool:
    return value.strip().startswith(SENTINEL_TIMESTAMP_PREFIXES)


@dataclass(frozen=True)
class BatchProfile:
    row_count: int
    columns: dict[str, dict[str, float]]


def _rate(count: int, total: int) -> float:
    return round(count / total, 6) if total else 0.0


def _numeric_profile(values: list[Value]) -> dict[str, float]:
    total = len(values)
    nulls = sum(1 for v in values if is_null(v))
    parsed: list[Decimal] = []
    unparseable = 0
    sentinels = 0
    for value in values:
        if is_null(value):
            continue
        assert value is not None
        number = parse_number(value)
        if number is None:
            unparseable += 1
        elif is_sentinel_number(number):
            sentinels += 1
        else:
            parsed.append(number)
    metrics = {
        "null_rate": _rate(nulls, total),
        "unparseable_rate": _rate(unparseable, total),
        "sentinel_rate": _rate(sentinels, total),
    }
    if parsed:
        floats = [float(n) for n in parsed]
        metrics.update(
            mean=round(statistics.fmean(floats), 6),
            stddev=round(statistics.pstdev(floats), 6) if len(floats) > 1 else 0.0,
            minimum=min(floats),
            maximum=max(floats),
            distinct_ratio=_rate(len(set(parsed)), len(parsed)),
            zero_rate=_rate(sum(1 for n in parsed if n == 0), len(parsed)),
        )
    return metrics


def _text_profile(values: list[Value]) -> dict[str, float]:
    total = len(values)
    present = [v for v in values if not is_null(v)]
    metrics = {"null_rate": _rate(total - len(present), total)}
    if present:
        text = [v for v in present if v is not None]
        characters = sum(len(v) for v in text)
        metrics.update(
            distinct_ratio=_rate(len(set(text)), len(text)),
            min_length=float(min(len(v) for v in text)),
            max_length=float(max(len(v) for v in text)),
            digit_rate=_rate(sum(c.isdigit() for v in text for c in v), characters),
            alpha_rate=_rate(sum(c.isalpha() for v in text for c in v), characters),
        )
    return metrics


def _timestamp_profile(values: list[Value]) -> dict[str, float]:
    from nightshift.intake.structure import parse_timestamp

    total = len(values)
    nulls = sum(1 for v in values if is_null(v))
    unparseable = sum(1 for v in values if not is_null(v) and v is not None and parse_timestamp(v) is None)
    sentinels = sum(1 for v in values if not is_null(v) and v is not None and is_sentinel_timestamp(v))
    return {
        "null_rate": _rate(nulls, total),
        "unparseable_rate": _rate(unparseable, total),
        "sentinel_rate": _rate(sentinels, total),
    }


def profile_column(spec: ColumnSpec, values: list[Value]) -> dict[str, float]:
    if spec.data_type == "numeric":
        return _numeric_profile(values)
    if spec.data_type == "timestamp":
        return _timestamp_profile(values)
    return _text_profile(values)


def profile_rows(rows: Sequence[Row], specs: Sequence[ColumnSpec] = FEED_COLUMNS) -> BatchProfile:
    """Profile every non-optional catalog column of a batch."""
    columns = {
        spec.name: profile_column(spec, [row.get(spec.name) for row in rows]) for spec in specs if not spec.optional
    }
    return BatchProfile(len(rows), columns)
