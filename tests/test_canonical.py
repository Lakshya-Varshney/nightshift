from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from enum import StrEnum

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel

from nightshift.canonical import GENESIS_HASH, canonical_json, sha256_hex


def test_keys_are_sorted_and_there_is_no_whitespace() -> None:
    assert canonical_json({"b": 1, "a": [1, 2], "c": None}) == '{"a":[1,2],"b":1,"c":null}'


def test_key_order_does_not_change_the_output() -> None:
    assert canonical_json({"x": 1, "y": 2}) == canonical_json({"y": 2, "x": 1})


def test_output_is_ascii_only() -> None:
    text = canonical_json({"name": "café ☃"})
    assert text.isascii()
    assert json.loads(text) == {"name": "café ☃"}


def test_booleans_are_not_numbers() -> None:
    assert canonical_json([True, False, 1, 0]) == "[true,false,1,0]"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1.5, "1.5"),
        (1.50, "1.5"),
        (3.0, "3"),
        (-0.0, "0"),
        (0.0, "0"),
        (1e-7, "0.0000001"),
        (1e22, "10000000000000000000000"),
        (Decimal("2.500"), "2.5"),
        (Decimal("0.10"), "0.1"),
        (-12.25, "-12.25"),
    ],
)
def test_numbers_are_plain_decimals(value: float | Decimal, expected: str) -> None:
    assert canonical_json(value) == expected


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), Decimal("NaN")])
def test_non_finite_numbers_are_rejected(bad: float | Decimal) -> None:
    with pytest.raises(ValueError, match="non-finite"):
        canonical_json(bad)


def test_datetimes_become_utc_with_microseconds() -> None:
    moment = datetime(2026, 11, 28, 5, 30, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert canonical_json(moment) == '"2026-11-28T00:00:00.000000Z"'


def test_the_same_instant_in_two_zones_is_identical() -> None:
    utc = datetime(2026, 11, 27, 18, 0, 0, 123456, tzinfo=UTC)
    ist = utc.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert canonical_json(utc) == canonical_json(ist)


def test_naive_datetimes_are_rejected() -> None:
    with pytest.raises(ValueError, match="naive"):
        canonical_json(datetime(2026, 11, 27, 18, 0, 0))


def test_non_string_keys_are_rejected() -> None:
    with pytest.raises(TypeError, match="keys must be strings"):
        canonical_json({1: "a"})


@pytest.mark.parametrize("bad", [b"bytes", {1, 2}, object()])
def test_unsupported_types_are_rejected_not_guessed_at(bad: object) -> None:
    with pytest.raises(TypeError, match="cannot canonicalise"):
        canonical_json(bad)


class Colour(StrEnum):
    RED = "red"


class Box(BaseModel):
    colour: Colour
    size: int


def test_enums_and_models_serialise_by_value() -> None:
    assert canonical_json(Box(colour=Colour.RED, size=3)) == '{"colour":"red","size":3}'


def test_sha256_matches_a_known_digest() -> None:
    assert sha256_hex("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert len(GENESIS_HASH) == 64


json_scalars = st.none() | st.booleans() | st.integers() | st.text()
json_values = st.recursive(
    json_scalars | st.floats(allow_nan=False, allow_infinity=False),
    lambda children: st.lists(children, max_size=4) | st.dictionaries(st.text(), children, max_size=4),
    max_leaves=12,
)


@given(json_values)
def test_canonical_form_is_a_fixed_point(value: object) -> None:
    """Parse the output and serialise again: nothing changes. This is the property that keeps the
    database copy and the file copy of the trace hashing to the same value."""
    once = canonical_json(value)
    assert canonical_json(json.loads(once)) == once


@given(json_values)
def test_exact_decimal_parsing_gives_the_same_text(value: object) -> None:
    """Postgres jsonb keeps numbers exactly. Reading them back as Decimal must hash the same."""
    once = canonical_json(value)
    assert canonical_json(json.loads(once, parse_float=Decimal)) == once
