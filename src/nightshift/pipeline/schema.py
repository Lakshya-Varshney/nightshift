"""The ShopSmart feed: its columns, its calendar, and how a batch is named (CLAUDE.md section 6).

Everything here is a constant or a pure function, so seed, ingest, the chaos generator and the
auditor all agree on what a batch is. The database copy of the column list is meta.catalog,
written from FEED_COLUMNS by `nightshift seed`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

SEED = 20261128
"""Fixed seed for Faker and for every random draw, so a seed run is reproducible."""

FEED = "orders"
FEED_SCHEMA = "prod"

HISTORY_START = datetime(2026, 11, 14, 0, 0, tzinfo=UTC)
HISTORY_END = datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
"""14 days of hourly batches: 2026-11-14 00:00 up to, not including, 2026-11-28 00:00 UTC.
Two full weeks, so every hour of the week has exactly two samples."""

HISTORY_HOURS = int((HISTORY_END - HISTORY_START).total_seconds() // 3600)

CUSTOMER_COUNT = 400
CUSTOMER_PREFIX = "C"

STATUSES = ("completed", "pending", "cancelled", "refunded")


@dataclass(frozen=True)
class ColumnSpec:
    name: str
    data_type: str
    nullable: bool = False
    key: bool = False
    optional: bool = False
    allowed_values: tuple[str, ...] | None = None


FEED_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("order_id", "text", key=True),
    ColumnSpec("customer_id", "text"),
    ColumnSpec("order_ts", "timestamp"),
    ColumnSpec("amount", "numeric"),
    ColumnSpec("shipping_amount", "numeric"),
    ColumnSpec("discount_amount", "numeric"),
    ColumnSpec("status", "text", allowed_values=STATUSES),
    ColumnSpec("channel", "text", nullable=True, optional=True),
)
"""Columns of a batch file, in the order the producer writes them. `channel` is the contracted
additive column: upstream may add it, and the catalog already allows it."""

REQUIRED_COLUMNS = tuple(c.name for c in FEED_COLUMNS if not c.optional)
FEED_COLUMN_NAMES = tuple(c.name for c in FEED_COLUMNS)
NUMERIC_COLUMNS = tuple(c.name for c in FEED_COLUMNS if c.data_type == "numeric")
TEXT_COLUMNS = tuple(c.name for c in FEED_COLUMNS if c.data_type == "text")

CONTRACTED_ALIASES = {"cust_id": "customer_id"}
"""Renames the upstream team agreed in advance (written to meta.column_aliases)."""

TABLE_INFO = (
    # (table, kind, criticality, owner, description)
    ("orders", "source", "normal", "platform", "Hourly order batches landed as CSV, then published."),
    ("customers", "table", "normal", "growth", "Reference table: one row per customer."),
    ("daily_revenue", "table", "critical", "finance", "Revenue and order count per UTC day."),
    ("customer_ltv", "table", "normal", "growth", "Order count and lifetime value per customer."),
)
LINEAGE = (("orders", "daily_revenue"), ("orders", "customer_ltv"), ("customers", "customer_ltv"))

BATCH_FILE_PATTERN = re.compile(r"^orders_(\d{4})(\d{2})(\d{2})(\d{2})\.csv$")
"""The only file names the watcher recognises. Anything else is held as unrecognized_file."""


def batch_stem(hour: datetime) -> str:
    return f"orders_{hour.astimezone(UTC):%Y%m%d%H}"


def batch_file_name(hour: datetime) -> str:
    return f"{batch_stem(hour)}.csv"


def hour_from_file_name(name: str) -> datetime | None:
    """The UTC hour a batch file name claims, or None if the name is not a batch name."""
    match = BATCH_FILE_PATTERN.match(name)
    if match is None:
        return None
    year, month, day, hour = (int(group) for group in match.groups())
    try:
        return datetime(year, month, day, hour, tzinfo=UTC)
    except ValueError:
        return None


def hour_from_batch_id(batch_id: str) -> datetime | None:
    """batch_id is the file stem, optionally followed by _r2, _r3 ..."""
    stem = batch_id.split("_r", 1)[0] if re.search(r"_r\d+$", batch_id) else batch_id
    return hour_from_file_name(f"{stem}.csv")


def hour_of_week(moment: datetime) -> int:
    """0..167 with Monday 00:00 UTC = 0."""
    moment = moment.astimezone(UTC)
    return moment.weekday() * 24 + moment.hour


def history_hours() -> list[datetime]:
    return [HISTORY_START + timedelta(hours=i) for i in range(HISTORY_HOURS)]


def next_batch_hour() -> datetime:
    """The first hour after the seeded history."""
    return HISTORY_END


def customer_id(number: int) -> str:
    return f"{CUSTOMER_PREFIX}{number:04d}"
