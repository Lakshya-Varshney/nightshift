"""POST /notices: a way to hand the agent a notice over HTTP. It only writes a file.

The control plane now accepts untrusted bytes, so this module does as little as possible with them:

* it never parses, decodes or interprets the body (the agent's normalizer does that, inside its own process);
* the file name is generated here, never taken from the client, so there is no path to traverse;
* the extension must be one of a short allowlist and the body is capped;
* the bytes go to a `.part` file first (the watcher ignores that suffix) and are moved into the notices folder with
  one `os.replace`, so the agent never sees half a notice.

It calls no model and holds no key. A notice that is accepted here is exactly as untrusted as one dropped in the folder.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

ALLOWED_EXTENSIONS = frozenset({"eml", "txt", "log", "md", "html", "json"})
MAX_NOTICE_BYTES = 1_048_576


class NoticeRefused(Exception):
    """The notice was not accepted. `status` is the HTTP status to answer with."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def clean_extension(value: str | None) -> str:
    extension = (value or "txt").strip().lower().lstrip(".")
    if extension not in ALLOWED_EXTENSIONS:
        raise NoticeRefused(415, f"extension must be one of: {', '.join(sorted(ALLOWED_EXTENSIONS))}")
    return extension


def write_notice(directory: Path, extension: str, data: bytes, prefix: str = "notice") -> Path:
    """Write `data` as `<directory>/<prefix>-<utc time>-<random>.<extension>` through a `.part` file and one os.replace."""
    extension = clean_extension(extension)
    if not data:
        raise NoticeRefused(400, "the notice is empty")
    directory.mkdir(parents=True, exist_ok=True)
    name = f"{prefix}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(4)}"
    temporary, final = directory / f"{name}.{extension}.part", directory / f"{name}.{extension}"
    try:
        temporary.write_bytes(data)
        os.replace(temporary, final)
    finally:
        temporary.unlink(missing_ok=True)
    return final


async def store_notice(
    directory: Path, extension: str, body: AsyncIterator[bytes], declared_length: int | None, prefix: str = "notice"
) -> Path:
    """Read the body (capped) and store it unread. Refuses before reading when the declared length is already too big."""
    clean_extension(extension)
    if declared_length is not None and declared_length > MAX_NOTICE_BYTES:
        raise NoticeRefused(413, f"a notice may be at most {MAX_NOTICE_BYTES} bytes")
    data = bytearray()
    async for chunk in body:
        data += chunk
        if len(data) > MAX_NOTICE_BYTES:
            raise NoticeRefused(413, f"a notice may be at most {MAX_NOTICE_BYTES} bytes")
    return write_notice(directory, extension, bytes(data), prefix)


async def store_alert(directory: Path, body: AsyncIterator[bytes], declared_length: int | None) -> Path:
    """POST /alerts: an alert payload is JSON, stored unread as `alert-*.json` in the notices folder.

    Every text field in it is as untrusted as a notice: the agent's normalizer flattens the string leaves, strips hidden
    characters and renames unknown keys, exactly as it does for a `.json` notice. An alert never reaches the gate or
    changes a threshold, and it cannot grant approval. A body that is not valid JSON is still stored: the normalizer
    falls back to its text path and flags it `truncated_json`, so an alert is never silently dropped.
    """
    return await store_notice(directory, "json", body, declared_length, prefix="alert")
