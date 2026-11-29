"""Cassettes: recorded model responses, keyed by the sha256 of the canonical request.

A cassette file is `<key>.json` holding the redacted request (for a human reading it), the full response and
how it was recorded. Mock mode replays them with no key and no network.

The key must be the same on every run for the same question, or replay never hits. So the hash covers only
what the model actually decides on (model, messages, tools, tool_choice, response_format, token limit,
temperature) and normalises the one thing that is random by design: the per-request tag that wraps untrusted
text (`untrusted_<16 hex>`) becomes a fixed placeholder for hashing only. The live request keeps its random name.
Evidence is cited by local references (t1, t2, ...) and never by run-scoped trace event ids, for the same reason.

Honesty rule: only live recordings belong in src/nightshift/llm/cassettes/. Test doubles live under tests/ and
their output is never written here. Every cassette says in `meta.recorded_by` what produced it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nightshift.canonical import canonical_json, sha256_hex

CASSETTE_DIR = Path(__file__).parent / "cassettes"
_TAG = re.compile(r"untrusted_[0-9a-f]{16}")
_HASHED_FIELDS = (
    "model",
    "messages",
    "tools",
    "tool_choice",
    "response_format",
    "max_completion_tokens",
    "temperature",
    "reasoning_effort",
)


def request_key(request: dict[str, Any]) -> str:
    """sha256 of the canonical request, with the random untrusted-text tag normalised."""
    body = {name: request[name] for name in _HASHED_FIELDS if name in request}
    text = _TAG.sub("untrusted_TAG", canonical_json(body))
    return sha256_hex(text)


@dataclass(frozen=True)
class Cassette:
    key: str
    request: dict[str, Any]
    response: dict[str, Any]
    meta: dict[str, Any]


class CassetteStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or CASSETTE_DIR

    def path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def load(self, key: str) -> Cassette | None:
        try:
            data = json.loads(self.path(key).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        return Cassette(data["key"], data["request"], data["response"], data["meta"])

    def save(self, cassette: Cassette) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.path(cassette.key)
        body = {"key": cassette.key, "request": cassette.request, "response": cassette.response, "meta": cassette.meta}
        path.write_text(
            json.dumps(body, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
        return path

    def keys(self) -> list[str]:
        return sorted(p.stem for p in self.directory.glob("*.json")) if self.directory.exists() else []
