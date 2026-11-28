"""Deterministic ShopSmart data: customers, and the exact bytes of any hour's batch file.

history_bytes(hour) is a pure function of the hour, so seed can record 336 receipts, and the
chaos generator can reproduce yesterday's file byte for byte for the stale re-upload scenario.

Realism that the baselines and the negative controls depend on:
* weekday and weekend volumes differ (weekend is about 70% lower);
* nights are quieter than days;
* shipping_amount and discount_amount have clearly different distributions, so a silent swap
  of the two columns is detectable.

All files are written with LF line endings and UTF-8 and no byte-order mark, in binary, so a
file's SHA-256 does not depend on the platform.
"""

from __future__ import annotations

import csv
import io
import random
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from faker import Faker

from nightshift.pipeline.schema import (
    CUSTOMER_COUNT,
    FEED_COLUMN_NAMES,
    HISTORY_START,
    SEED,
    STATUSES,
    customer_id,
)

HOURLY_CURVE = (
    8, 6, 5, 4, 4, 6, 10, 18, 30, 42, 52, 58,
    62, 60, 58, 56, 60, 66, 70, 68, 58, 44, 28, 14,
)  # fmt: skip
"""Expected weekday orders for each UTC hour of the day. Nights are quiet."""

WEEKEND_FACTOR = 0.3
"""Saturday and Sunday run at 30% of a weekday: about 70% fewer rows."""

MIN_ROWS = 2

Row = dict[str, str]


def _money(value: float) -> str:
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def expected_rows(hour: datetime) -> float:
    """The volume the generator aims for in this hour, before noise."""
    hour = hour.astimezone(UTC)
    factor = WEEKEND_FACTOR if hour.weekday() >= 5 else 1.0
    return HOURLY_CURVE[hour.hour] * factor


def make_customers() -> list[dict[str, object]]:
    """The reference table. Faker with a fixed seed, so every run creates the same people."""
    fake = Faker()
    fake.seed_instance(SEED)
    rng = random.Random(f"{SEED}:customers")
    customers = []
    for number in range(1, CUSTOMER_COUNT + 1):
        created = HISTORY_START - timedelta(days=rng.randint(15, 700), seconds=rng.randint(0, 86399))
        customers.append(
            {
                "customer_id": customer_id(number),
                "name": fake.name(),
                "email": fake.safe_email(),
                "created_at": created,
            }
        )
    return customers


def _hour_rng(hour: datetime, stream: str) -> random.Random:
    return random.Random(f"{SEED}:{stream}:{hour.astimezone(UTC):%Y%m%d%H}")


def make_rows(hour: datetime) -> list[Row]:
    """The clean rows of one hour's batch, as the strings that appear in the file."""
    hour = hour.astimezone(UTC)
    rng = _hour_rng(hour, "orders")
    count = max(MIN_ROWS, round(expected_rows(hour) * rng.uniform(0.85, 1.15)))
    stamp = f"{hour:%Y%m%d%H}"
    rows: list[Row] = []
    for index in range(1, count + 1):
        amount = min(600.0, max(5.0, rng.lognormvariate(3.6, 0.5)))
        shipping = rng.choices((0.0, 4.99, 9.99), weights=(0.55, 0.30, 0.15))[0]
        discount = 0.0 if rng.random() < 0.70 else amount * rng.choice((0.05, 0.10, 0.15, 0.20))
        moment = hour + timedelta(seconds=rng.randint(0, 3599))
        rows.append(
            {
                "order_id": f"O{stamp}{index:04d}",
                "customer_id": customer_id(int(CUSTOMER_COUNT * rng.random() ** 2) + 1),
                "order_ts": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "amount": _money(amount),
                "shipping_amount": _money(shipping),
                "discount_amount": _money(discount),
                "status": rng.choices(STATUSES, weights=(0.85, 0.08, 0.04, 0.03))[0],
            }
        )
    rows.sort(key=lambda row: row["order_ts"])
    return rows


def arrival_delay_minutes(hour: datetime) -> float:
    """How long after the hour ends the file arrives: 2 to 8 minutes, deterministic."""
    return round(2 + _hour_rng(hour, "arrival").random() * 6, 3)


def arrival_time(hour: datetime) -> datetime:
    return hour.astimezone(UTC) + timedelta(hours=1, minutes=arrival_delay_minutes(hour))


def to_csv_bytes(columns: Sequence[str], rows: Sequence[Row]) -> bytes:
    """Render a CSV as UTF-8 bytes with LF endings, independent of the operating system."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([row.get(column, "") for column in columns])
    return buffer.getvalue().encode("utf-8")


def history_bytes(hour: datetime) -> bytes:
    """The exact bytes of the clean batch file for this hour."""
    return to_csv_bytes([c for c in FEED_COLUMN_NAMES if c != "channel"], make_rows(hour))
