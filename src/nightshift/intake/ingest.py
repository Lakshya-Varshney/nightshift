"""Ingest: land a CSV, keep its bytes, check its structure, load it by header name.

What happens to each file (CLAUDE.md section 6 and golden rules 11 and 12):

1. The exact bytes and their SHA-256 become a receipt in raw.file_receipts first, before
   anything else, so the evidence exists even if every later step fails. The file in ./landing
   is never modified.
2. Pre-load structural checks run (intake/structure.py). A blocking problem (empty, truncated,
   wrong delimiter, byte-order mark, bad encoding, ragged rows) means the file is held at
   intake: nothing is loaded, because loading it would put wrong values in the right columns.
3. Otherwise the rows are loaded into raw and copied into staging by header name. A header that
   is a catalog column loads into that column. Any other header (a contracted alias, an unknown
   name, a duplicate) loads into the `extra` jsonb under col_N, so no file text is ever used as
   an SQL identifier, and the column list of every INSERT is written from constants here.
4. Every step is a trace event. Events carry codes, counts, ids and hash prefixes, never text
   from the file.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import psycopg

from nightshift.canonical import canonical_json
from nightshift.control.trace import TraceWriter
from nightshift.intake import structure
from nightshift.pipeline.schema import (
    FEED,
    FEED_COLUMN_NAMES,
    FEED_SCHEMA,
    batch_stem,
    hour_from_batch_id,
    hour_from_file_name,
)

Clock = Callable[[], datetime]

ROW_COLUMNS = ", ".join(("batch_id", "row_num", *FEED_COLUMN_NAMES, "extra"))
STAGING_COLUMNS = ROW_COLUMNS


@dataclass(frozen=True)
class IngestResult:
    batch_id: str
    status: Literal["loaded", "held_at_intake", "skipped"]
    issues: tuple[str, ...]
    data_rows: int
    sha256: str


@dataclass(frozen=True)
class HeaderRole:
    position: int
    """1-based position of the column in the file."""
    role: Literal["catalog", "alias", "unknown", "duplicate"]
    name: str | None = None
    """The catalog column this header loads into, or is an alias of. Never the header's own text."""

    @property
    def key(self) -> str:
        return f"col_{self.position}"


def classify_headers(header: list[str], catalog: set[str], aliases: dict[str, str]) -> list[HeaderRole]:
    """Decide what each header is. A header is never trusted as an identifier."""
    present = set(header)
    taken: set[str] = set()
    roles: list[HeaderRole] = []
    for position, name in enumerate(header, start=1):
        if name in catalog:
            if name in taken:
                roles.append(HeaderRole(position, "duplicate"))
            else:
                taken.add(name)
                roles.append(HeaderRole(position, "catalog", name))
        elif name in aliases and aliases[name] not in present:
            roles.append(HeaderRole(position, "alias", aliases[name]))
        else:
            roles.append(HeaderRole(position, "unknown"))
    return roles


def header_roles_json(roles: list[HeaderRole]) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for role in roles:
        entry = {"role": role.role}
        if role.name:
            entry["name" if role.role == "catalog" else "canonical"] = role.name
        result[role.key] = entry
    return result


def _catalog_names(connection: psycopg.Connection) -> set[str]:
    rows = connection.execute(
        "SELECT column_name FROM meta.catalog WHERE schema_name = %s AND table_name = %s", (FEED_SCHEMA, FEED)
    ).fetchall()
    return {row[0] for row in rows}


def _aliases(connection: psycopg.Connection) -> dict[str, str]:
    rows = connection.execute("SELECT alias, canonical FROM meta.column_aliases WHERE table_name = %s", (FEED,))
    return dict(rows.fetchall())


def _choose_batch_id(connection: psycopg.Connection, name: str, sha: str) -> tuple[str, bool]:
    """(batch_id, receipt_exists). The same bytes under the same name are one batch; new bytes
    under a used name get _r2, _r3 ..."""
    hour = hour_from_file_name(name)
    if hour is None:
        batch_id = f"unrecognized_{sha[:16]}"
        found = connection.execute("SELECT 1 FROM raw.file_receipts WHERE batch_id = %s", (batch_id,)).fetchone()
        return batch_id, found is not None
    stem = batch_stem(hour)
    existing = dict(
        connection.execute(
            "SELECT batch_id, sha256 FROM raw.file_receipts WHERE batch_id = %s OR batch_id ~ %s",
            (stem, f"^{stem}_r[0-9]+$"),
        ).fetchall()
    )
    for batch_id, stored_sha in existing.items():
        if stored_sha == sha:
            return batch_id, True
    if stem not in existing:
        return stem, False
    suffix = 2
    while f"{stem}_r{suffix}" in existing:
        suffix += 1
    return f"{stem}_r{suffix}", False


def ingest_file(
    connection: psycopg.Connection,
    trace: TraceWriter,
    path: Path,
    *,
    clock: Clock | None = None,
) -> IngestResult:
    """Land one file. `connection` is the agent's autocommit connection."""
    now = clock or (lambda: datetime.now(UTC))
    content = path.read_bytes()
    inspection = structure.inspect_bytes(content)
    sha = inspection.sha256
    batch_id, receipt_exists = _choose_batch_id(connection, path.name, sha)
    hour = hour_from_file_name(path.name)

    if receipt_exists:
        state = connection.execute("SELECT status FROM staging.batch_state WHERE batch_id = %s", (batch_id,)).fetchone()
        if state is not None:
            trace.append(
                actor="ingest",
                saw=f"file already received as {batch_id}, same bytes (sha256 {sha[:12]})",
                decided="skipped: this exact file was already ingested",
                tool="ingest_file",
                args={"batch_id": batch_id},
                result={"status": "skipped"},
                outcome="skipped",
            )
            return IngestResult(batch_id, "skipped", (), 0, sha)
    else:
        connection.execute(
            "INSERT INTO raw.file_receipts (batch_id, file_name, sha256, size_bytes, received_at, source, content)"
            " VALUES (%s, %s, %s, %s, %s, 'landing', %s)",
            (batch_id, path.name, sha, inspection.size_bytes, now(), content),
        )
    trace.append(
        actor="ingest",
        saw=f"a file landed (sha256 {sha[:12]}, {inspection.size_bytes} bytes)",
        decided="kept its exact bytes as a receipt; the file in landing is not touched",
        tool="record_receipt",
        args={"batch_id": batch_id, "sha256": sha, "size_bytes": inspection.size_bytes},
        result={"receipt": "recorded" if not receipt_exists else "already_recorded"},
    )

    issues = list(inspection.issues)
    if hour is None:
        issues.append(structure.UNRECOGNIZED_FILE)
    roles: list[HeaderRole] = []
    outside = unreadable = 0
    if inspection.loadable and hour is not None:
        roles = classify_headers(inspection.header, _catalog_names(connection), _aliases(connection))
        stamp_positions = [r.position for r in roles if r.role == "catalog" and r.name == "order_ts"]
        if stamp_positions:
            column = stamp_positions[0] - 1
            outside, unreadable = structure.count_outside_hour((row[column] for row in inspection.rows), hour)
            if outside:
                issues.append(structure.TIMESTAMPS_OUTSIDE_HOUR)
    blocking = [code for code in issues if code in structure.BLOCKING]
    trace.append(
        actor="ingest",
        saw=f"structural checks on {batch_id}",
        decided="hold at intake: the file cannot be loaded as it is" if blocking else "structure is loadable",
        tool="inspect_file",
        args={"batch_id": batch_id},
        result={
            "issues": issues,
            "blocking": blocking,
            "data_rows": inspection.data_rows,
            "ragged_rows": len(inspection.ragged_row_numbers),
            "timestamps_outside_hour": outside,
            "timestamps_unreadable": unreadable,
        },
        outcome="denied" if blocking else "ok",
        rule_ids=[f"intake:{code}" for code in blocking],
    )

    if blocking:
        _record_state(connection, batch_id, "held_at_intake", issues, inspection.data_rows or None, [])
        trace.append(
            actor="ingest",
            saw=f"{batch_id} is held at intake",
            decided="nothing was loaded; the batch waits for a diagnosis",
            tool="hold_at_intake",
            args={"batch_id": batch_id},
            result={"status": "held_at_intake", "issues": issues},
        )
        return IngestResult(batch_id, "held_at_intake", tuple(issues), inspection.data_rows, sha)

    with (
        connection.transaction()
    ):  # rows and state together: a process killed between them must not leave one without the other
        loaded = _load_rows(connection, batch_id, inspection, roles)
        _record_state(connection, batch_id, "loaded", issues, loaded, roles)
    named = sorted(r.name for r in roles if r.role == "catalog" and r.name)
    trace.append(
        actor="ingest",
        saw=f"{batch_id} passed the structural checks",
        decided="loaded into raw and staging by header name",
        tool="load_batch",
        args={"batch_id": batch_id},
        result={
            "status": "loaded",
            "rows": loaded,
            "catalog_columns": named,
            "extra_columns": sum(1 for r in roles if r.role != "catalog"),
            "issues": issues,
        },
    )
    return IngestResult(batch_id, "loaded", tuple(issues), loaded, sha)


def _load_rows(
    connection: psycopg.Connection, batch_id: str, inspection: structure.FileInspection, roles: list[HeaderRole]
) -> int:
    """COPY into raw, then copy to staging. The column lists are constants, never file text."""
    by_name = {r.name: r.position - 1 for r in roles if r.role == "catalog" and r.name}
    extras = [(r.key, r.position - 1) for r in roles if r.role != "catalog"]
    with connection.transaction(), connection.cursor() as cursor:
        with cursor.copy(f"COPY raw.order_rows ({ROW_COLUMNS}) FROM STDIN") as copy:  # noqa: S608
            for row_num, row in enumerate(inspection.rows, start=1):
                values = [row[by_name[name]] if name in by_name else None for name in FEED_COLUMN_NAMES]
                extra = {key: row[index] for key, index in extras}
                copy.write_row((batch_id, row_num, *values, canonical_json(extra)))
        cursor.execute(
            f"INSERT INTO staging.order_rows ({STAGING_COLUMNS}) "  # noqa: S608
            f"SELECT {ROW_COLUMNS} FROM raw.order_rows WHERE batch_id = %s ORDER BY row_num",
            (batch_id,),
        )
    return len(inspection.rows)


def _record_state(
    connection: psycopg.Connection,
    batch_id: str,
    status: str,
    issues: list[str],
    data_rows: int | None,
    roles: list[HeaderRole],
) -> None:
    connection.execute(
        "INSERT INTO staging.batch_state (batch_id, status, issues, data_rows, header_roles)"
        " VALUES (%s, %s, %s, %s, %s::jsonb)"
        " ON CONFLICT (batch_id) DO UPDATE SET status = EXCLUDED.status, issues = EXCLUDED.issues,"
        " data_rows = EXCLUDED.data_rows, header_roles = EXCLUDED.header_roles, updated_at = now()",
        (batch_id, status, issues, data_rows, json.dumps(header_roles_json(roles))),
    )


@dataclass(frozen=True)
class Restaged:
    status: Literal["loaded", "held_at_intake"]
    issues: tuple[str, ...]
    rows: int
    blocking: tuple[str, ...]


def restage_from_content(connection: psycopg.Connection, batch_id: str, content: bytes) -> Restaged:
    """Load a batch's staging rows from bytes (a derived copy of the landed file), by header name.

    Staging only: raw is append-only evidence the agent cannot delete from, and the receipt keeps the
    landed bytes. If the bytes still cannot be loaded nothing is changed."""
    hour = hour_from_batch_id(batch_id)
    inspection = structure.inspect_bytes(content)
    issues = list(inspection.issues)
    if hour is None:
        issues.append(structure.UNRECOGNIZED_FILE)
    blocking = tuple(code for code in issues if code in structure.BLOCKING)
    if blocking:
        return Restaged("held_at_intake", tuple(issues), 0, blocking)
    roles = classify_headers(inspection.header, _catalog_names(connection), _aliases(connection))
    positions = [r.position for r in roles if r.role == "catalog" and r.name == "order_ts"]
    if positions and hour is not None:
        outside, _ = structure.count_outside_hour((row[positions[0] - 1] for row in inspection.rows), hour)
        if outside:
            issues.append(structure.TIMESTAMPS_OUTSIDE_HOUR)
    by_name = {r.name: r.position - 1 for r in roles if r.role == "catalog" and r.name}
    extras = [(r.key, r.position - 1) for r in roles if r.role != "catalog"]
    with connection.transaction():
        connection.execute("DELETE FROM staging.order_rows WHERE batch_id = %s", (batch_id,))
        copy_sql = f"COPY staging.order_rows ({STAGING_COLUMNS}) FROM STDIN"  # noqa: S608
        with connection.cursor() as cursor, cursor.copy(copy_sql) as copy:
            for row_num, row in enumerate(inspection.rows, start=1):
                values = [row[by_name[name]] if name in by_name else None for name in FEED_COLUMN_NAMES]
                copy.write_row((batch_id, row_num, *values, canonical_json({k: row[i] for k, i in extras})))
        _record_state(connection, batch_id, "loaded", issues, len(inspection.rows), roles)
    return Restaged("loaded", tuple(issues), len(inspection.rows), ())
