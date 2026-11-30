"""`verify-trace latest` and `replay latest` must find the file copy of a run that `demo` or `judge` made (it is not in traces/)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nightshift.control.trace import find_trace_file, latest_run_id


@pytest.mark.parametrize("folder", ["", "examples", "demo", "judge"])
def test_a_trace_file_is_found_in_every_folder_a_run_can_be_kept_in(tmp_path: Path, folder: str) -> None:
    target = tmp_path / folder
    target.mkdir(parents=True, exist_ok=True)
    (target / "run-20261130T000000Z-abc123.jsonl").write_text("{}\n", encoding="utf-8")
    assert find_trace_file(tmp_path, "run-20261130T000000Z-abc123") == target / "run-20261130T000000Z-abc123.jsonl"


def test_a_run_nobody_kept_is_not_found(tmp_path: Path) -> None:
    assert find_trace_file(tmp_path, "run-20261130T000000Z-nope00") is None


def test_latest_without_a_database_looks_in_the_demo_folder_too(tmp_path: Path) -> None:
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "run-20261130T000000Z-abc123.jsonl").write_text("{}\n", encoding="utf-8")
    assert latest_run_id(None, tmp_path) == "run-20261130T000000Z-abc123"
