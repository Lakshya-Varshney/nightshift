"""One canonical JSON function, used for every hash and for both copies of the trace.

The trace is stored twice (the control.trace table and traces/<run_id>.jsonl) and each event
carries sha256(prev_hash + canonical_json(event without hash)). If the database copy and the
file copy were serialised differently, the hashes would disagree even when nothing was
tampered with. So there is exactly one serialiser, and it is deliberately strict:

* object keys sorted, no whitespace, ASCII-only output;
* datetimes must be timezone-aware and are written as UTC, always with microseconds;
* numbers are written as plain decimals with no exponent and no trailing zeros, so a value
  that goes through Postgres jsonb and back is serialised to the same text;
* NaN and infinity, bytes, and anything not plain data are rejected, not guessed at.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel

GENESIS_HASH = "0" * 64
"""prev_hash of the first event of a run."""


def _number(value: Decimal | float) -> str:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"cannot canonicalise non-finite number: {value!r}")
        value = Decimal(repr(value))
    elif not value.is_finite():
        raise ValueError(f"cannot canonicalise non-finite number: {value!r}")
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def _datetime(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("cannot canonicalise a naive datetime: attach a timezone first")
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _encode(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Enum):
        return _encode(value.value)
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, float | Decimal):
        return _number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True)
    if isinstance(value, datetime):
        return json.dumps(_datetime(value))
    if isinstance(value, date):
        return json.dumps(value.isoformat())
    if isinstance(value, BaseModel):
        return _encode(value.model_dump(mode="python"))
    if isinstance(value, Mapping):
        for key in value:
            if not isinstance(key, str):
                raise TypeError(f"object keys must be strings, got {type(key).__name__}")
        items = (f"{json.dumps(key, ensure_ascii=True)}:{_encode(value[key])}" for key in sorted(value))
        return "{" + ",".join(items) + "}"
    if isinstance(value, list | tuple):
        return "[" + ",".join(_encode(item) for item in value) + "]"
    raise TypeError(f"cannot canonicalise {type(value).__name__}")


def canonical_json(value: Any) -> str:
    """Serialise value to its one canonical JSON text."""
    return _encode(value)


def sha256_hex(text: str) -> str:
    """sha256 of the UTF-8 bytes of text, as lowercase hex."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
