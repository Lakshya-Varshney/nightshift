"""The trace store: an append-only, hash-chained record of every step (CLAUDE.md section 12).

Every event is stored twice, in the control.trace table and as one line of
traces/<run_id>.jsonl, and both copies are serialised by the one canonical_json function. Each
event carries hash = sha256(prev_hash + canonical_json(event without hash)), so editing any
event breaks every link after it, and the two copies can be compared line by line.

Writer rules that come from the database roles (db/init/05_grants.sql):

* ns_agent can INSERT into control.trace but not SELECT from it, so the writer keeps seq and
  prev_hash in memory. One TraceWriter owns one run_id; a new process starts a new run.
* Because of that, INSERT ... RETURNING is never used.
* The database insert commits first, in its own autocommit statement, and the file line is
  appended after it. If the file write then fails the error is raised, never swallowed, and
  verify-trace reports the missing line.

The reader (verify_run) connects as ns_control, which can SELECT the table.
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

import psycopg
from pydantic import ValidationError

from nightshift.canonical import GENESIS_HASH, canonical_json
from nightshift.contracts import Outcome, TraceEvent

TRACE_COLUMNS = (
    "id, run_id, incident_id, seq, ts, actor, saw, decided, tool, args, result, "
    "outcome, rule_ids, tokens, latency_ms, prev_hash, hash"
)

_COLUMN_NAMES = tuple(name.strip() for name in TRACE_COLUMNS.split(","))

_INSERT = f"""
INSERT INTO control.trace ({TRACE_COLUMNS})
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb, %s, %s, %s)
"""  # noqa: S608 (the column list is a module constant)

Clock = Callable[[], datetime]


class TraceError(RuntimeError):
    """A trace event could not be recorded. The caller must treat the step as not traced."""


class TraceMirrorError(TraceError):
    """The event is in the database but its line could not be appended to the JSONL file."""


def new_run_id(now: datetime | None = None) -> str:
    """A fresh run id such as run-20261128T101500Z-3fa9c2. Matches the EntityId pattern."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"run-{stamp}-{secrets.token_hex(3)}"


def trace_path(traces_dir: Path, run_id: str) -> Path:
    return traces_dir / f"{run_id}.jsonl"


def event_to_line(event: TraceEvent) -> str:
    """The one text form of an event, used for the JSONL file and for comparisons."""
    return canonical_json(event.model_dump(mode="python"))


def _forbidden_text(value: Any) -> str | None:
    """Postgres rejects NUL in text and jsonb, and lone surrogates in jsonb. Find either."""
    if isinstance(value, str):
        if "\x00" in value:
            return "NUL byte"
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            return "unpaired surrogate"
        return None
    if isinstance(value, Mapping):
        for key, item in value.items():
            problem = _forbidden_text(key) or _forbidden_text(item)
            if problem:
                return problem
    elif isinstance(value, list | tuple):
        for item in value:
            problem = _forbidden_text(item)
            if problem:
                return problem
    return None


class TraceWriter:
    """Appends events for one run. Not safe to share between processes or between runs."""

    def __init__(
        self,
        connection: psycopg.Connection,
        traces_dir: Path,
        run_id: str | None = None,
        *,
        clock: Clock | None = None,
    ) -> None:
        if not connection.autocommit:
            raise TraceError("the trace connection must be autocommit: each event commits on its own")
        self.run_id = run_id or new_run_id()
        self._connection = connection
        self._path = trace_path(traces_dir, self.run_id)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._seq = 0
        self._prev_hash = GENESIS_HASH
        traces_dir.mkdir(parents=True, exist_ok=True)
        if self._path.exists():
            raise TraceError(f"{self._path} already exists: a run id is used once")
        self._file: IO[bytes] | None = self._path.open("xb")

    @property
    def path(self) -> Path:
        return self._path

    @property
    def count(self) -> int:
        """How many events this writer has recorded."""
        return self._seq

    def append(
        self,
        *,
        actor: str,
        saw: str,
        decided: str,
        tool: str | None = None,
        args: Mapping[str, Any] | None = None,
        result: Mapping[str, Any] | None = None,
        outcome: Outcome = "ok",
        rule_ids: Sequence[str] = (),
        tokens: Mapping[str, int] | None = None,
        latency_ms: int = 0,
        incident_id: str | None = None,
    ) -> TraceEvent:
        """Record one step. Returns the sealed event. Raises TraceError if it was not recorded."""
        if self._file is None:
            raise TraceError("this trace writer is closed")
        body = {
            "id": f"{self.run_id}:{self._seq}",
            "run_id": self.run_id,
            "incident_id": incident_id,
            "seq": self._seq,
            "ts": self._clock(),
            "actor": actor,
            "saw": saw,
            "decided": decided,
            "tool": tool,
            "args": dict(args) if args is not None else None,
            "result": dict(result) if result is not None else None,
            "outcome": outcome,
            "rule_ids": list(rule_ids),
            "tokens": dict(tokens or {}),
            "latency_ms": latency_ms,
            "prev_hash": self._prev_hash,
        }
        problem = _forbidden_text(body)
        if problem:
            raise TraceError(f"event {self._seq} contains an {problem}, which the database cannot store")
        event = TraceEvent.seal(**body)
        self._insert(event)
        self._seq += 1
        self._prev_hash = event.hash
        self._mirror(event)
        return event

    def _insert(self, event: TraceEvent) -> None:
        try:
            self._connection.execute(
                _INSERT,
                (
                    event.id,
                    event.run_id,
                    event.incident_id,
                    event.seq,
                    event.ts,
                    event.actor,
                    event.saw,
                    event.decided,
                    event.tool,
                    None if event.args is None else canonical_json(event.args),
                    None if event.result is None else canonical_json(event.result),
                    event.outcome,
                    event.rule_ids,
                    canonical_json(event.tokens),
                    event.latency_ms,
                    event.prev_hash,
                    event.hash,
                ),
            )
        except psycopg.Error as error:
            raise TraceError(f"event {event.seq} was not recorded in the database: {error}") from error

    def _mirror(self, event: TraceEvent) -> None:
        assert self._file is not None
        try:
            self._file.write(event_to_line(event).encode("utf-8") + b"\n")
            self._file.flush()
        except OSError as error:
            raise TraceMirrorError(f"event {event.seq} is in the database but not in {self._path}: {error}") from error

    def close(self) -> None:
        if self._file is not None:
            try:
                self._file.flush()
                os.fsync(self._file.fileno())
            finally:
                self._file.close()
                self._file = None

    def __enter__(self) -> TraceWriter:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


# ---------------------------------------------------------------- verification


@dataclass(frozen=True)
class Fault:
    """The first thing wrong with a run's trace."""

    where: str
    """"file", "database" or "copies"."""
    seq: int | None
    message: str

    def __str__(self) -> str:
        place = f" at seq {self.seq}" if self.seq is not None else ""
        return f"{self.where}{place}: {self.message}"


@dataclass(frozen=True)
class VerifyReport:
    run_id: str
    file_events: int
    database_events: int
    fault: Fault | None
    file_only: bool = False
    """True when only the file copy was checked: the database holds no copy of this run (a fresh clone, an example)."""

    @property
    def ok(self) -> bool:
        return self.fault is None

    def summary(self) -> str:
        if self.fault is None and self.file_only:
            return (
                f"OK {self.run_id}: {self.file_events} events, hash chain intact (file only: the database has no copy of "
                "this run, so the two copies were not compared)"
            )
        if self.fault is None:
            return (
                f"OK {self.run_id}: {self.database_events} events, hash chain intact in both copies, "
                "database and file agree"
            )
        return f"BROKEN {self.run_id}: first broken link: {self.fault}"


def check_chain(events: Sequence[TraceEvent], run_id: str, where: str) -> Fault | None:
    """The chain rules: one run, seq 0..n-1 with no gaps, genesis first, each prev_hash the
    previous hash. Each event's own hash was already checked when it was built."""
    previous = GENESIS_HASH
    for position, event in enumerate(events):
        if event.run_id != run_id:
            return Fault(where, event.seq, f"event belongs to run {event.run_id}, not {run_id}")
        if event.seq != position:
            return Fault(where, event.seq, f"expected seq {position}: an event is missing, duplicated or out of order")
        if event.prev_hash != previous:
            return Fault(where, event.seq, "prev_hash does not match the hash of the previous event")
        previous = event.hash
    return None


def compare_copies(db_events: Sequence[TraceEvent], file_events: Sequence[TraceEvent]) -> Fault | None:
    """The database and file copies must hold the same events, hash for hash."""
    for db_event, file_event in zip(db_events, file_events, strict=False):
        if db_event.hash != file_event.hash:
            return Fault("copies", db_event.seq, "database and file hold different events here")
        if event_to_line(db_event) != event_to_line(file_event):
            return Fault("copies", db_event.seq, "database and file serialise this event differently")
    if len(db_events) != len(file_events):
        shorter = "file" if len(file_events) < len(db_events) else "database"
        return Fault(
            "copies",
            min(len(db_events), len(file_events)),
            f"the {shorter} copy is shorter: {len(db_events)} events in the database, {len(file_events)} in the file",
        )
    return None


def read_file_events(path: Path) -> tuple[list[TraceEvent], Fault | None]:
    """Parse a JSONL trace. Stops at the first line that is not a valid, correctly hashed event."""
    events: list[TraceEvent] = []
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return events, Fault("file", None, f"{path} does not exist")
    for number, line in enumerate(raw.split(b"\n")[:-1] if raw.endswith(b"\n") else raw.split(b"\n")):
        try:
            event = TraceEvent.model_validate_json(line)
        except ValidationError as error:
            bad_hash = "hash does not match" in str(error)
            reason = "hash does not match its contents" if bad_hash else "is not a valid event"
            return events, Fault("file", len(events), f"line {number + 1} {reason}")
        if event_to_line(event).encode("utf-8") != line:
            return events, Fault("file", event.seq, f"line {number + 1} is not in canonical form")
        events.append(event)
    return events, None


def read_database_events(connection: psycopg.Connection, run_id: str) -> tuple[list[TraceEvent], Fault | None]:
    rows = connection.execute(
        f"SELECT {TRACE_COLUMNS} FROM control.trace WHERE run_id = %s ORDER BY seq",  # noqa: S608
        (run_id,),
    ).fetchall()
    events: list[TraceEvent] = []
    for row in rows:
        values = dict(zip(_COLUMN_NAMES, row, strict=True))
        values["rule_ids"] = list(values["rule_ids"])
        try:
            events.append(TraceEvent(**values))
        except ValidationError:
            return events, Fault("database", values["seq"], "row hash does not match its contents")
    return events, None


def verify_file(path: Path) -> VerifyReport:
    """Check the hash chain from the file alone: every event's own hash, the canonical form, genesis and the links.

    This is what a stranger with a fresh clone and an empty database can run on a committed trace."""
    events, fault = read_file_events(path)
    fault = fault or check_chain(events, path.stem, "file")
    if fault is None and not events:
        fault = Fault("file", None, "the file holds no events")
    return VerifyReport(path.stem, len(events), 0, fault, file_only=True)


EXTRA_TRACE_FOLDERS = ("examples", "demo", "judge")
"""Folders under the traces folder that can hold a run's file copy besides the folder itself."""


def find_trace_file(traces_dir: Path, run_id: str) -> Path | None:
    """<traces_dir>/<run_id>.jsonl, or a copy under examples/ (curated), demo/ (`demo` keeps its trace there) or judge/."""
    for folder in (traces_dir, *(traces_dir / name for name in EXTRA_TRACE_FOLDERS)):
        candidate = folder / f"{run_id}.jsonl"
        if candidate.is_file():
            return candidate
    return None


def latest_run_id(connection: psycopg.Connection | None, traces_dir: Path) -> str | None:
    """The newest run that did work (an agent run, not the control plane's or the seed's), from the database if it is there,
    otherwise the newest trace file."""
    if connection is not None:
        row = connection.execute(
            "SELECT run_id FROM control.trace WHERE actor NOT IN ('control', 'seed') ORDER BY ts DESC, seq DESC LIMIT 1"
        ).fetchone()
        if row:
            return str(row[0])
    files = [
        p
        for folder in (traces_dir, *(traces_dir / name for name in EXTRA_TRACE_FOLDERS))
        if folder.is_dir()
        for p in folder.glob("run-*.jsonl")
    ]
    return max(files, key=lambda p: p.stat().st_mtime).stem if files else None


def verify_run(
    connection: psycopg.Connection, traces_dir: Path, run_id: str, file_path: Path | None = None
) -> VerifyReport:
    """Check the hash chain of both copies and that they agree. Reports the first broken link."""
    path = file_path or find_trace_file(traces_dir, run_id) or trace_path(traces_dir, run_id)
    file_events, fault = read_file_events(path)
    fault = fault or check_chain(file_events, run_id, "file")
    db_events, db_fault = read_database_events(connection, run_id)
    db_fault = db_fault or check_chain(db_events, run_id, "database")
    if not db_events and db_fault is None:
        db_fault = Fault("database", None, f"no events for run {run_id}")
    fault = fault or db_fault or compare_copies(db_events, file_events)
    return VerifyReport(run_id, len(file_events), len(db_events), fault)
