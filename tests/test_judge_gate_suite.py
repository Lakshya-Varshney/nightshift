"""`judge` must not pass when the gate suite could not run: a check that did not run is not a check that passed."""

from __future__ import annotations

import subprocess
from typing import Any

import pytest

from nightshift import judge


def _fake_run(returncode: int, stdout: str, stderr: str) -> Any:
    def run(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], returncode, stdout, stderr)

    return run


def test_a_missing_pytest_fails_the_gate_suite_step(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(judge.subprocess, "run", _fake_run(1, "", "No module named pytest"))
    text, passed = judge._gate_suite()
    assert passed is False and "NOT RUN" in text and ".[dev]" in text


def test_a_failing_gate_suite_fails_and_a_passing_one_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(judge.subprocess, "run", _fake_run(1, "1 failed, 5 passed in 1.0s", ""))
    assert judge._gate_suite()[1] is False
    monkeypatch.setattr(judge.subprocess, "run", _fake_run(0, "162 passed in 9.0s", ""))
    text, passed = judge._gate_suite()
    assert passed is True and text.startswith("162 passed")
