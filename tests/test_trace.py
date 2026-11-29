"""The trace store: hash chain, database and file copies, and tamper detection."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

from nightshift.canonical import GENESIS_HASH
from nightshift.cli import main
from nightshift.contracts import TraceEvent
from nightshift.control.trace import (
    TraceError,
    TraceMirrorError,
    TraceWriter,
    VerifyReport,
    check_chain,
    compare_copies,
    event_to_line,
    new_run_id,
    read_database_events,
    read_file_events,
    trace_path,
    verify_run,
)

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("database"), pytest.mark.fresh_connections]

Connect = Callable[..., psycopg.Connection]

T0 = datetime(2026, 11, 28, 10, 0, 0, 123456, tzinfo=UTC)


def _clock() -> Callable[[], datetime]:
    state = {"n": 0}

    def tick() -> datetime:
        state["n"] += 1
        return T0 + timedelta(seconds=state["n"], microseconds=state["n"])

    return tick


def _write_run(connect: Connect, traces_dir: Path, events: int) -> str:
    """Record `events` varied events as ns_agent, the role the agent really uses."""
    with TraceWriter(connect("agent"), traces_dir, clock=_clock()) as writer:
        for i in range(events):
            writer.append(
                actor="auditor" if i % 2 else "ingest",
                saw=f'batch {i} café 👩‍💻 "quoted" back\\slash',
                decided="continue" if i % 3 else "hold",
                tool="profile_column" if i % 4 == 0 else None,
                args={"batch_id": f"orders_{i:03d}", "ratio": 0.1 * i, "tiny": 1e-7, "big": 10**20 + i}
                if i % 2
                else None,
                result={"rows": i, "mean": 12.5 + i / 7, "nested": {"ok": True, "none": None, "list": [1, 2.5, "x"]}}
                if i % 5
                else None,
                outcome="ok" if i % 7 else "denied",
                rule_ids=[f"R{i % 3}"] if i % 7 == 0 else [],
                tokens={"input": i, "output": 2 * i} if i % 6 == 0 else {},
                latency_ms=i,
                incident_id=f"inc-{i // 10}" if i % 2 else None,
            )
        return writer.run_id


def _verify(connect: Connect, traces_dir: Path, run_id: str) -> VerifyReport:
    return verify_run(connect("control"), traces_dir, run_id)


# ---------------------------------------------------------------- the two copies agree


def test_database_and_file_copies_agree_for_a_run_with_many_events(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 300)
    report = _verify(connect, tmp_path, run_id)
    assert report.ok, report.summary()
    assert report.file_events == report.database_events == 300

    file_events, file_fault = read_file_events(trace_path(tmp_path, run_id))
    db_events, db_fault = read_database_events(connect("control"), run_id)
    assert file_fault is None and db_fault is None
    assert [event_to_line(e) for e in db_events] == [event_to_line(e) for e in file_events]
    assert compare_copies(db_events, file_events) is None


def test_the_chain_starts_at_genesis_and_links_every_event(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 25)
    events, _ = read_file_events(trace_path(tmp_path, run_id))
    assert events[0].prev_hash == GENESIS_HASH
    assert [e.seq for e in events] == list(range(25))
    assert all(events[i].prev_hash == events[i - 1].hash for i in range(1, 25))
    assert all(e.id == f"{run_id}:{e.seq}" for e in events)


def test_the_agent_role_can_write_without_being_able_to_read_the_trace(connect: Connect, tmp_path: Path) -> None:
    _write_run(connect, tmp_path, 3)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        connect("agent").execute("SELECT count(*) FROM control.trace")


def test_the_file_is_one_canonical_line_per_event_with_lf_endings(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 10)
    raw = trace_path(tmp_path, run_id).read_bytes()
    assert raw.endswith(b"\n") and b"\r" not in raw
    lines = raw.decode("utf-8").split("\n")[:-1]
    assert len(lines) == 10
    assert all(event_to_line(TraceEvent.model_validate_json(line)) == line for line in lines)
    assert all(json.loads(line)["run_id"] == run_id for line in lines)


# ---------------------------------------------------------------- tamper detection


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").split("\n")[:-1]


def _save(path: Path, lines: list[str]) -> None:
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8") if lines else b"")


@pytest.mark.parametrize("index", range(12))
def test_editing_any_line_of_the_file_makes_verification_fail(connect: Connect, tmp_path: Path, index: int) -> None:
    run_id = _write_run(connect, tmp_path, 12)
    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    assert '"saw":"batch' in lines[index]
    lines[index] = lines[index].replace('"saw":"batch', '"saw":"batcH', 1)
    _save(path, lines)

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok
    assert report.fault is not None and report.fault.where == "file"
    assert f"line {index + 1}" in str(report.fault)
    assert "hash does not match" in str(report.fault)


def test_a_forged_event_with_a_recomputed_hash_breaks_the_next_link(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 8)
    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    original = TraceEvent.model_validate_json(lines[3])
    forged = TraceEvent.seal(**{**original.model_dump(mode="python", exclude={"hash"}), "decided": "approve"})
    lines[3] = event_to_line(forged)
    _save(path, lines)

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok and report.fault is not None
    assert report.fault.seq == 4 and report.fault.where == "file"
    assert "prev_hash" in report.fault.message


def test_forging_the_last_event_is_caught_by_comparing_with_the_database(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 8)
    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    original = TraceEvent.model_validate_json(lines[-1])
    forged = TraceEvent.seal(**{**original.model_dump(mode="python", exclude={"hash"}), "decided": "approve"})
    lines[-1] = event_to_line(forged)
    _save(path, lines)

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok and report.fault is not None
    assert report.fault.where == "copies" and report.fault.seq == 7


def test_deleting_the_last_line_is_caught(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 9)
    path = trace_path(tmp_path, run_id)
    _save(path, _lines(path)[:-1])

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok and report.fault is not None
    assert report.fault.where == "copies" and "file copy is shorter" in report.fault.message
    assert (report.file_events, report.database_events) == (8, 9)


def test_deleting_a_middle_line_is_caught(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 9)
    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    del lines[4]
    _save(path, lines)

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok and report.fault is not None
    assert report.fault.where == "file" and report.fault.seq == 5


def test_reordering_two_lines_is_caught(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 9)
    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    lines[2], lines[3] = lines[3], lines[2]
    _save(path, lines)

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok and report.fault is not None and report.fault.where == "file"


def test_duplicating_a_line_is_caught(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 6)
    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    lines.insert(3, lines[2])
    _save(path, lines)

    assert not _verify(connect, tmp_path, run_id).ok


def test_an_extra_forged_line_at_the_end_is_caught(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 6)
    path = trace_path(tmp_path, run_id)
    events, _ = read_file_events(path)
    extra = TraceEvent.seal(
        id=f"{run_id}:6",
        run_id=run_id,
        seq=6,
        ts=T0,
        actor="executor",
        saw="x",
        decided="delete prod",
        outcome="ok",
        prev_hash=events[-1].hash,
    )
    with path.open("ab") as handle:
        handle.write(event_to_line(extra).encode("utf-8") + b"\n")

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok and report.fault is not None
    assert report.fault.where == "copies" and "database copy is shorter" in report.fault.message


def test_a_line_that_is_not_json_is_reported_not_raised(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 5)
    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    lines[2] = "{not json"
    _save(path, lines)

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok and report.fault is not None and "line 3" in str(report.fault)


def test_a_non_canonical_line_is_reported(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 5)
    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    lines[1] = json.dumps(json.loads(lines[1]), indent=1).replace("\n", " ")
    _save(path, lines)

    report = _verify(connect, tmp_path, run_id)
    assert not report.ok and report.fault is not None and "canonical" in report.fault.message


def test_a_missing_file_and_an_unknown_run_are_reported(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 3)
    trace_path(tmp_path, run_id).unlink()
    assert "does not exist" in str(_verify(connect, tmp_path, run_id).fault)

    unknown = new_run_id()
    trace_path(tmp_path, unknown).write_bytes(b"")
    assert not _verify(connect, tmp_path, unknown).ok


def test_the_database_refuses_to_change_or_delete_a_trace_row(connect: Connect, tmp_path: Path) -> None:
    run_id = _write_run(connect, tmp_path, 3)
    admin = connect("admin")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        admin.execute("UPDATE control.trace SET decided = 'approve' WHERE run_id = %s", (run_id,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        admin.execute("DELETE FROM control.trace WHERE run_id = %s", (run_id,))
    assert _verify(connect, tmp_path, run_id).ok


# ---------------------------------------------------------------- the chain rules, without a database


def _chain(n: int, run_id: str = "run-x") -> list[TraceEvent]:
    events: list[TraceEvent] = []
    prev = GENESIS_HASH
    for seq in range(n):
        event = TraceEvent.seal(
            id=f"{run_id}:{seq}",
            run_id=run_id,
            seq=seq,
            ts=T0,
            actor="ingest",
            saw="s",
            decided="d",
            outcome="ok",
            prev_hash=prev,
        )
        events.append(event)
        prev = event.hash
    return events


def test_check_chain_accepts_a_good_chain_and_names_the_first_bad_link() -> None:
    events = _chain(6)
    assert check_chain(events, "run-x", "database") is None

    gap = [*events[:2], *events[3:]]
    fault = check_chain(gap, "run-x", "database")
    assert fault is not None and fault.seq == 3 and fault.where == "database"

    assert check_chain(events, "run-other", "file") is not None
    assert check_chain(events[1:], "run-x", "file") is not None


def test_a_database_copy_that_differs_from_the_file_is_reported_at_the_first_difference() -> None:
    good = _chain(5)
    other = _chain(5)
    changed = TraceEvent.seal(**{**other[3].model_dump(mode="python", exclude={"hash"}), "saw": "z"})
    swapped = [*good[:3], changed, good[4]]
    fault = compare_copies(good, swapped)
    assert fault is not None and fault.where == "copies" and fault.seq == 3


# ---------------------------------------------------------------- writer rules


def test_nul_bytes_and_lone_surrogates_are_refused_before_any_write(connect: Connect, tmp_path: Path) -> None:
    with TraceWriter(connect("agent"), tmp_path) as writer:
        for bad in ("a\x00b", "a\ud800b"):
            with pytest.raises(TraceError):
                writer.append(actor="ingest", saw=bad, decided="x")
            with pytest.raises(TraceError):
                writer.append(actor="ingest", saw="ok", decided="x", result={"k": [bad]})
        assert writer.count == 0
        writer.append(actor="ingest", saw="fine", decided="x")
        run_id = writer.run_id
    assert _verify(connect, tmp_path, run_id).ok


def test_a_writer_needs_an_autocommit_connection_and_a_fresh_run_id(connect: Connect, tmp_path: Path) -> None:
    with pytest.raises(TraceError, match="autocommit"):
        TraceWriter(connect("agent", autocommit=False), tmp_path)
    run_id = new_run_id()
    with TraceWriter(connect("agent"), tmp_path, run_id=run_id) as writer:
        writer.append(actor="ingest", saw="a", decided="b")
    with pytest.raises(TraceError, match="already exists"):
        TraceWriter(connect("agent"), tmp_path, run_id=run_id)


def test_a_closed_writer_refuses_events(connect: Connect, tmp_path: Path) -> None:
    writer = TraceWriter(connect("agent"), tmp_path)
    writer.close()
    with pytest.raises(TraceError, match="closed"):
        writer.append(actor="ingest", saw="a", decided="b")


def test_a_failed_file_write_is_raised_and_verification_sees_it(connect: Connect, tmp_path: Path) -> None:
    class Broken:
        def write(self, _data: bytes) -> int:
            raise OSError("disk full")

        def flush(self) -> None:
            raise OSError("disk full")

        def close(self) -> None:
            pass

        def fileno(self) -> int:
            return 0

    writer = TraceWriter(connect("agent"), tmp_path)
    writer.append(actor="ingest", saw="first", decided="ok")
    real = writer._file  # noqa: SLF001
    writer._file = Broken()  # type: ignore[assignment]  # noqa: SLF001
    with pytest.raises(TraceMirrorError, match="disk full"):
        writer.append(actor="ingest", saw="second", decided="ok")
    writer._file = real  # noqa: SLF001
    writer.close()

    report = _verify(connect, tmp_path, writer.run_id)
    assert not report.ok and report.fault is not None and "file copy is shorter" in report.fault.message


def test_a_database_failure_is_raised_and_nothing_reaches_the_file(connect: Connect, tmp_path: Path) -> None:
    connection = connect("agent")
    writer = TraceWriter(connection, tmp_path)
    connection.close()
    with pytest.raises(TraceError):
        writer.append(actor="ingest", saw="a", decided="b")
    assert writer.count == 0
    assert trace_path(tmp_path, writer.run_id).read_bytes() == b""
    writer.close()


# ---------------------------------------------------------------- the command


def test_verify_trace_command_reports_ok_and_the_first_broken_link(
    connect: Connect, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run_id = _write_run(connect, tmp_path, 20)
    assert main(["verify-trace", run_id, "--traces-dir", str(tmp_path)]) == 0
    assert capsys.readouterr().out.startswith(f"OK {run_id}: 20 events")

    path = trace_path(tmp_path, run_id)
    lines = _lines(path)
    lines[7] = lines[7].replace('"decided":"', '"decided":"x', 1)
    _save(path, lines)
    assert main(["verify-trace", run_id, "--traces-dir", str(tmp_path)]) == 1
    assert capsys.readouterr().out.startswith(f"BROKEN {run_id}: first broken link: file")
