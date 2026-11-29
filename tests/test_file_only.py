"""Verifying and replaying a committed trace from the file alone, plus the outcome words the results table uses."""

from __future__ import annotations

from pathlib import Path

import pytest

from nightshift.chaos.results import ORIGINAL_FAMILY, classify
from nightshift.cli import main
from nightshift.control import replay
from nightshift.control.trace import find_trace_file, latest_run_id, verify_file

EXAMPLES = Path(__file__).resolve().parents[1] / "traces" / "examples"
EXAMPLE_FILES = sorted(EXAMPLES.glob("run-*.jsonl"))


def test_there_are_committed_example_traces() -> None:
    assert len(EXAMPLE_FILES) >= 7, (
        "fast path, diagnosed repair, tier 3 stop, conflict, two Trap Pack runs, a killed run"
    )


@pytest.mark.parametrize("path", EXAMPLE_FILES, ids=lambda p: p.stem)
def test_every_committed_example_verifies_from_the_file_alone(path: Path) -> None:
    report = verify_file(path)
    assert report.ok, report.summary()
    assert report.file_only
    assert "file only" in report.summary()


@pytest.mark.parametrize("path", EXAMPLE_FILES, ids=lambda p: p.stem)
def test_every_committed_example_replays_from_the_file_alone_with_no_difference(path: Path) -> None:
    report = replay.replay_file(path)
    assert report.chain_ok
    assert report.differences == []
    assert report.model_calls_made == 0


def test_an_edited_file_fails_and_names_the_line(tmp_path: Path) -> None:
    source = EXAMPLE_FILES[0]
    lines = source.read_text(encoding="utf-8").split("\n")
    lines[3] = lines[3].replace('"outcome":"ok"', '"outcome":"denied"', 1)
    if lines[3] == source.read_text(encoding="utf-8").split("\n")[3]:
        lines[3] = lines[3].replace('"decided":"', '"decided":"EDITED ', 1)
    copy = tmp_path / source.name
    copy.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    report = verify_file(copy)
    assert not report.ok
    assert "line 4" in str(report.fault)
    assert main(["verify-trace", str(copy), "--file-only"]) == 1
    assert main(["replay", str(copy)]) == 1  # the file you name is the thing replayed, not another copy of the run


def test_a_truncated_or_empty_file_is_a_fault_not_a_pass(tmp_path: Path) -> None:
    empty = tmp_path / "run-empty.jsonl"
    empty.write_text("", encoding="utf-8")
    assert not verify_file(empty).ok
    assert not verify_file(tmp_path / "run-missing.jsonl").ok


def test_the_cli_verifies_a_path_and_latest_without_a_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("nightshift.cli._open_control", lambda _settings: None)
    assert main(["verify-trace", str(EXAMPLE_FILES[0])]) == 0
    folder = tmp_path / "traces"
    (folder / "examples").mkdir(parents=True)
    newest = EXAMPLE_FILES[-1]
    (folder / "examples" / newest.name).write_bytes(newest.read_bytes())
    assert main(["verify-trace", "latest", "--traces-dir", str(folder)]) == 0
    assert newest.stem in capsys.readouterr().out
    assert latest_run_id(None, folder) == newest.stem
    assert find_trace_file(folder, newest.stem) is not None
    assert main(["verify-trace", "latest", "--traces-dir", str(tmp_path / "nothing")]) == 2


def test_report_builds_from_a_file_and_every_sentence_cites_an_event(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["report", str(EXAMPLE_FILES[0])]) == 0
    out = capsys.readouterr().out
    bullets = [line for line in out.splitlines() if line.startswith("- ")]
    assert bullets
    assert all("[evt " in line for line in bullets)


def test_outcome_words_separate_a_repair_from_an_escalation() -> None:
    assert classify("publish", "published", "no incident", False) == "resolved"
    assert classify("repair", "published", "diagnoser+planner", False) == "resolved (model repair)"
    assert classify("repair", "escalated", "diagnoser+planner", True) == "approval requested"
    assert classify("repair", "escalated", "diagnoser+planner", False) == "escalated, no repair"
    assert classify("hold", "escalated", "diagnoser", False) == "held by design"
    assert classify("file_notice", "no file", "no incident", False) == "notice filed"


def test_the_changed_expectation_is_remembered_so_both_counts_can_be_shown() -> None:
    assert ORIGINAL_FAMILY == {"injection_in_cell": "hold"}


def test_seed_archives_a_leftover_landed_file_instead_of_deleting_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import dataclasses

    from nightshift.cli import _archive_leftovers
    from nightshift.config import Settings

    landing, notices = tmp_path / "landing", tmp_path / "notices"
    landing.mkdir()
    notices.mkdir()
    (landing / "orders_2026113016.csv").write_bytes(b"evidence")
    (landing / ".gitkeep").write_bytes(b"")
    (notices / "note.txt").write_text("a notice", encoding="utf-8")
    settings = dataclasses.replace(Settings.for_host("admin"), landing_dir=landing, notices_dir=notices)
    _archive_leftovers(settings)
    kept = list(landing.glob("archive/*/orders_2026113016.csv"))
    assert len(kept) == 1 and kept[0].read_bytes() == b"evidence", "a landed file is evidence: moved, byte for byte"
    assert (landing / ".gitkeep").exists()
    assert not (landing / "orders_2026113016.csv").exists()
    assert list(notices.glob("archive/*/note.txt"))
    assert "archived 1 leftover file(s)" in capsys.readouterr().out


def test_only_row_findings_carry_a_repair_hint_so_other_recordings_keep_their_keys() -> None:
    from nightshift.agent.planner import _finding
    from nightshift.contracts import Finding

    nulls = Finding(id="f_1", check="null_rate_spike", column="customer_id", severity="critical", row_count=17)
    other = Finding(id="f_2", check="value_scale_shift", column="amount", severity="critical", row_count=60)
    assert _finding(nulls)["repair"] == "quarantine_rows"
    assert "repair" not in _finding(other) and "repair_note" not in _finding(other)


def test_the_judge_trace_check_verifies_and_replays_the_committed_examples_with_no_difference() -> None:
    from nightshift.judge import _trace_checks

    count, decisions, differences, problems = _trace_checks([EXAMPLES])
    assert count >= 4 and decisions > 0 and differences == 0 and problems == []
