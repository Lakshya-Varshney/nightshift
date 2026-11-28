"""Pre-load structural checks on a landed CSV file. Pure: bytes in, facts out (CLAUDE.md section 6).

Ingest uses it to decide whether a file can be loaded, and the auditor runs it again on the
immutable bytes in raw.file_receipts, so the two never disagree about what the file looked like.

What it reports are issue codes (a closed set of identifiers) and counts, never text from the
file. A code is blocking when the file cannot be loaded as it stands: loading it anyway would
put wrong values in the right columns, or silently lose rows.

Order of checks matters. The byte-order mark is looked for before the header is read, so a BOM
is reported as `utf8_bom` and not as a misleading schema change to the first column.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

UTF8_BOM = b"\xef\xbb\xbf"
UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
MAX_FILE_BYTES = 20 * 1024 * 1024

# Blocking issue codes: the file cannot be loaded as it is.
EMPTY_FILE = "empty_file"
HEADER_ONLY = "header_only"
UTF8_BOM_CODE = "utf8_bom"
UTF16 = "utf16"
NUL_BYTES = "nul_bytes"
NOT_UTF8 = "encoding_not_utf8"
BAD_DELIMITER = "bad_delimiter"
TRUNCATED = "truncated"
UNBALANCED_QUOTE = "unbalanced_quote"
RAGGED_ROWS = "ragged_rows"
FILE_TOO_LARGE = "file_too_large"
UNRECOGNIZED_FILE = "unrecognized_file"
BLOCKING = frozenset(
    {
        EMPTY_FILE, HEADER_ONLY, UTF8_BOM_CODE, UTF16, NUL_BYTES, NOT_UTF8, BAD_DELIMITER,
        TRUNCATED, UNBALANCED_QUOTE, RAGGED_ROWS, FILE_TOO_LARGE, UNRECOGNIZED_FILE,
    }
)  # fmt: skip

# Non-blocking: the file loads, and the auditor reports the rows.
TIMESTAMPS_OUTSIDE_HOUR = "timestamps_outside_hour"

OTHER_DELIMITERS = (";", "\t", "|")


@dataclass(frozen=True)
class FileInspection:
    sha256: str
    size_bytes: int
    has_bom: bool
    header: list[str] = field(default_factory=list, repr=False)
    """Header cells exactly as in the file. Untrusted text: never put it in a Finding or trace."""
    rows: list[list[str]] = field(default_factory=list, repr=False)
    """Data rows. Untrusted text."""
    ragged_row_numbers: tuple[int, ...] = ()
    issues: tuple[str, ...] = ()

    @property
    def blocking(self) -> tuple[str, ...]:
        return tuple(code for code in self.issues if code in BLOCKING)

    @property
    def loadable(self) -> bool:
        return not self.blocking

    @property
    def data_rows(self) -> int:
        return len(self.rows)


def parse_timestamp(value: str) -> datetime | None:
    """An ISO 8601 timestamp as an aware UTC datetime. A value with no offset is read as UTC."""
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def count_outside_hour(values: Iterable[str], hour: datetime) -> tuple[int, int]:
    """(rows whose timestamp is outside [hour, hour + 1h), rows whose timestamp cannot be read)."""
    start = hour.astimezone(UTC)
    end = start + timedelta(hours=1)
    outside = unreadable = 0
    for value in values:
        moment = parse_timestamp(value)
        if moment is None:
            unreadable += 1
        elif not start <= moment < end:
            outside += 1
    return outside, unreadable


def inspect_bytes(content: bytes) -> FileInspection:
    """Run the structural checks on a file's bytes. Never raises on bad input."""
    sha = hashlib.sha256(content).hexdigest()
    size = len(content)

    def stop(*codes: str, bom: bool = False) -> FileInspection:
        return FileInspection(sha, size, bom, issues=codes)

    if size == 0:
        return stop(EMPTY_FILE)
    if size > MAX_FILE_BYTES:
        return stop(FILE_TOO_LARGE)
    if content.startswith(UTF16_BOMS):
        return stop(UTF16)
    has_bom = content.startswith(UTF8_BOM)
    body = content[len(UTF8_BOM) :] if has_bom else content
    issues: list[str] = [UTF8_BOM_CODE] if has_bom else []
    if b"\x00" in body:
        return stop(*issues, NUL_BYTES, bom=has_bom)
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return stop(*issues, NOT_UTF8, bom=has_bom)
    if not text.strip():
        return stop(*issues, EMPTY_FILE, bom=has_bom)

    first_line = text.split("\n", 1)[0].rstrip("\r")
    try:
        header = next(csv.reader(io.StringIO(first_line, newline=""), strict=True))
    except (csv.Error, StopIteration):
        return stop(*issues, UNBALANCED_QUOTE, bom=has_bom)
    if len(header) == 1 and any(delimiter in first_line for delimiter in OTHER_DELIMITERS):
        return stop(*issues, BAD_DELIMITER, bom=has_bom)

    try:
        parsed = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except csv.Error:
        return stop(*issues, UNBALANCED_QUOTE, bom=has_bom)
    rows = [row for row in parsed[1:] if row]
    if not text.endswith("\n"):
        issues.append(TRUNCATED)
    ragged = tuple(number for number, row in enumerate(rows, start=1) if len(row) != len(header))
    if ragged:
        issues.append(RAGGED_ROWS)
    if not rows:
        issues.append(HEADER_ONLY)
    return FileInspection(sha, size, has_bom, header, rows, ragged, tuple(issues))
