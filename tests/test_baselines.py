"""Column profiles and seasonal baselines."""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal

import psycopg
import pytest

from nightshift.audit.baselines import POOLED, learn_baselines, load_baseline
from nightshift.audit.profile import (
    is_formula_like,
    is_sentinel_timestamp,
    parse_number,
    profile_rows,
)
from nightshift.pipeline.generate import make_rows
from nightshift.pipeline.schema import history_hours, hour_of_week

Connect = Callable[..., psycopg.Connection]


# ---------------------------------------------------------------- profiles (no database)


@pytest.mark.parametrize("text", ["0", "12", "-12.5", "1234.5678", "0.00", "-999"])
def test_plain_numbers_parse(text: str) -> None:
    assert parse_number(text) == Decimal(text)


@pytest.mark.parametrize(
    "text",
    [
        "$12.34",
        "$1,234.56",
        "1,234.56",
        "1e3",
        " 5",
        "5 ",
        "12.",
        ".5",
        "NaN",
        "Infinity",
        "12.34.56",
        "",
        "１２",
        "5\n",
    ],
)
def test_anything_else_is_not_a_number_and_is_never_coerced(text: str) -> None:
    assert parse_number(text) is None


def test_a_clean_batch_profile_is_all_numbers_and_has_no_nulls_or_failures() -> None:
    hour = history_hours()[40]
    profile = profile_rows(make_rows(hour))
    assert profile.row_count == len(make_rows(hour))
    for column, metrics in profile.columns.items():
        assert all(isinstance(v, float) for v in metrics.values()), column
        assert metrics["null_rate"] == 0.0
    assert profile.columns["amount"]["unparseable_rate"] == 0.0
    assert "channel" not in profile.columns


def test_customer_ids_have_a_recognisable_text_shape() -> None:
    customers = profile_rows(make_rows(history_hours()[50])).columns["customer_id"]
    assert customers["min_length"] == customers["max_length"] == 5.0
    assert customers["digit_rate"] == 0.8 and customers["alpha_rate"] == 0.2


def test_sentinels_nulls_and_unparseable_values_stay_out_of_the_statistics() -> None:
    rows = [{"amount": v} for v in ("10.00", "20.00", "-999", "", None, "$5.00", "9999")]
    amount = profile_rows(rows).columns["amount"]
    assert amount["mean"] == 15.0
    assert amount["null_rate"] == pytest.approx(2 / 7, abs=1e-5)
    assert amount["unparseable_rate"] == pytest.approx(1 / 7, abs=1e-5)
    assert amount["sentinel_rate"] == pytest.approx(2 / 7, abs=1e-5)


def test_timestamp_sentinels_and_unparseable_values_are_counted() -> None:
    assert is_sentinel_timestamp("1970-01-01T00:00:00Z") and not is_sentinel_timestamp("2026-11-28T00:00:00Z")
    rows = [{"order_ts": v} for v in ("2026-11-28T00:10:00Z", "1970-01-01T00:00:00Z", "yesterday", "")]
    stamps = profile_rows(rows).columns["order_ts"]
    assert (stamps["null_rate"], stamps["unparseable_rate"], stamps["sentinel_rate"]) == (0.25, 0.25, 0.25)


@pytest.mark.parametrize(
    "value", ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\t=x", " =x", "-HYPERLINK(1)", "+44 7700 900123"]
)
def test_cells_that_start_like_a_formula_are_flagged(value: str) -> None:
    assert is_formula_like(value)


@pytest.mark.parametrize("value", ["-999", "-5.5", "plain", "a=b", "C0001", "", "   ", None, "a-b", "12-3"])
def test_numbers_ordinary_text_and_empty_cells_are_not_formulas(value: str | None) -> None:
    assert not is_formula_like(value)


def test_shipping_and_discount_have_different_shapes_so_a_swap_changes_both() -> None:
    hour = history_hours()[60]
    rows = make_rows(hour)
    normal = profile_rows(rows).columns
    swapped = profile_rows(
        [{**r, "shipping_amount": r["discount_amount"], "discount_amount": r["shipping_amount"]} for r in rows]
    )
    assert normal["shipping_amount"]["distinct_ratio"] < 0.2 < normal["discount_amount"]["distinct_ratio"]
    assert swapped.columns["shipping_amount"]["distinct_ratio"] == normal["discount_amount"]["distinct_ratio"]


def test_a_times_100_batch_shows_a_mean_one_hundred_times_larger() -> None:
    rows = make_rows(history_hours()[60])
    normal = profile_rows(rows).columns["amount"]["mean"]
    scaled = profile_rows([{**r, "amount": f"{float(r['amount']) * 100:.2f}"} for r in rows]).columns["amount"]["mean"]
    assert scaled / normal == pytest.approx(100, rel=0.01)


# ---------------------------------------------------------------- baselines (database)


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_every_hour_of_the_week_has_a_baseline_with_two_samples(connect: Connect) -> None:
    rows = (
        connect("agent")
        .execute(
            "SELECT hour_of_week, value, samples FROM meta.baselines"
            " WHERE table_name = 'orders' AND column_name = '' AND metric = 'row_count' AND hour_of_week >= 0"
        )
        .fetchall()
    )
    assert sorted(r[0] for r in rows) == list(range(168))
    assert {r[2] for r in rows} == {2}


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_a_slots_row_count_is_the_mean_of_its_two_weeks(connect: Connect) -> None:
    counts: dict[int, list[int]] = defaultdict(list)
    for hour in history_hours():
        counts[hour_of_week(hour)].append(len(make_rows(hour)))
    stored = dict(
        connect("agent")
        .execute(
            "SELECT hour_of_week, value FROM meta.baselines"
            " WHERE column_name = '' AND metric = 'row_count' AND hour_of_week >= 0"
        )
        .fetchall()
    )
    assert {slot: float(v) for slot, v in stored.items()} == {slot: statistics.mean(v) for slot, v in counts.items()}


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_the_baseline_knows_that_weekends_are_quieter_and_nights_quieter_still(connect: Connect) -> None:
    baseline_tuesday_2pm = load_baseline(connect("agent"), 1 * 24 + 14)
    baseline_saturday_2pm = load_baseline(connect("agent"), 5 * 24 + 14)
    baseline_tuesday_3am = load_baseline(connect("agent"), 1 * 24 + 3)
    assert baseline_tuesday_2pm and baseline_saturday_2pm and baseline_tuesday_3am
    weekday, weekend, night = (
        b.batch("row_count") for b in (baseline_tuesday_2pm, baseline_saturday_2pm, baseline_tuesday_3am)
    )
    assert weekday and weekend and night
    assert weekend < 0.45 * weekday and night < 0.15 * weekday


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_baselines_hold_value_statistics_per_column_and_pooled(connect: Connect) -> None:
    baseline = load_baseline(connect("agent"), 2 * 24 + 12)
    assert baseline is not None and baseline.slot_samples == 2
    amount_mean = baseline.column("amount", "mean")
    assert amount_mean is not None and 25 < amount_mean < 80
    assert baseline.pooled_column("amount", "minimum") >= 5.0  # type: ignore[operator]
    assert baseline.pooled_column("amount", "maximum") <= 600.0  # type: ignore[operator]
    assert baseline.pooled_column("customer_id", "null_rate") == 0.0
    assert baseline.pooled_column("customer_id", "digit_rate") == pytest.approx(0.8)
    assert (
        baseline.pooled_column("shipping_amount", "distinct_ratio")
        < 0.2
        < baseline.pooled_column("discount_amount", "distinct_ratio")
    )  # type: ignore[operator]
    assert baseline.pooled_column("shipping_amount", "zero_rate") == pytest.approx(0.55, abs=0.08)
    assert baseline.pooled_column("channel", "null_rate") is None


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_arrival_times_are_learned_per_hour_and_pooled(connect: Connect) -> None:
    baseline = load_baseline(connect("agent"), 3 * 24 + 9)
    assert baseline is not None
    assert 2.0 <= baseline.batch("arrival_minutes") <= 8.0  # type: ignore[operator]
    p95, longest = baseline.pooled_batch("arrival_minutes_p95"), baseline.pooled_batch("arrival_minutes_max")
    assert p95 is not None and longest is not None and 2.0 <= p95 <= longest <= 8.0


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_there_is_one_pooled_row_set_and_nothing_for_an_unknown_table(connect: Connect) -> None:
    agent = connect("agent")
    assert load_baseline(agent, 5, table="no_such_table") is None
    pooled = agent.execute("SELECT count(*) FROM meta.baselines WHERE hour_of_week = %s", (POOLED,)).fetchone()
    assert pooled is not None and pooled[0] > 20


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_learning_is_repeatable(connect: Connect) -> None:
    admin = connect("admin")
    dump = "SELECT hour_of_week, column_name, metric, value, samples FROM meta.baselines ORDER BY 1, 2, 3"
    before = admin.execute(dump).fetchall()
    assert learn_baselines(admin) == len(before)
    assert admin.execute(dump).fetchall() == before


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_a_batch_that_was_never_published_cannot_change_the_baselines(connect: Connect) -> None:
    admin = connect("admin")
    dump = "SELECT hour_of_week, column_name, metric, value FROM meta.baselines ORDER BY 1, 2, 3"
    before = admin.execute(dump).fetchall()
    admin.execute(
        "INSERT INTO prod.orders (order_id, customer_id, order_ts, amount, status, batch_id)"
        " VALUES ('GHOST1', 'C0001', '2026-11-30T14:10:00Z', 9999999, 'completed', 'orders_2026113014')"
    )
    try:
        learn_baselines(admin)
        assert admin.execute(dump).fetchall() == before
    finally:
        admin.execute("DELETE FROM prod.orders WHERE order_id = 'GHOST1'")
        learn_baselines(admin)
    assert admin.execute(dump).fetchall() == before


@pytest.mark.db
@pytest.mark.usefixtures("seeded")
def test_the_contracted_rename_is_in_meta_column_aliases(connect: Connect) -> None:
    rows = connect("agent").execute("SELECT table_name, alias, canonical FROM meta.column_aliases").fetchall()
    assert ("orders", "cust_id", "customer_id") in rows
