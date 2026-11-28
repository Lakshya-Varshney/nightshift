"""The ruff configuration enforces the cancellation rules of CLAUDE.md section 12.

A rule that is configured but never exercised can silently stop working after a ruff upgrade, so
each rule is run against a deliberately broken snippet.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def codes_for(tmp_path: Path, source: str) -> set[str]:
    snippet = tmp_path / "snippet.py"
    snippet.write_text(source, encoding="utf-8")
    done = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--output-format",
            "json",
            "--config",
            str(ROOT / "pyproject.toml"),
            str(snippet),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return {item["code"] for item in json.loads(done.stdout)}


@pytest.mark.parametrize(
    ("name", "source", "expected"),
    [
        (
            "return in finally swallows a cancellation",
            "def f():\n    try:\n        pass\n    finally:\n        return 1\n",
            "B012",
        ),
        (
            "asyncio.shield",
            "import asyncio\n\nasync def f(coro):\n    return await asyncio.shield(coro)\n",
            "TID251",
        ),
        (
            "asyncio.to_thread",
            "import asyncio\n\nasync def f(fn):\n    return await asyncio.to_thread(fn)\n",
            "TID251",
        ),
        (
            "asyncio.wait_for",
            "import asyncio\n\nasync def f(coro):\n    return await asyncio.wait_for(coro, 1)\n",
            "TID251",
        ),
        ("bare except", "try:\n    pass\nexcept:\n    pass\n", "E722"),
        (
            "except BaseException",
            "try:\n    pass\nexcept BaseException:\n    pass\n",
            "BLE001",
        ),
        (
            "blocking sleep in async code",
            "import time\n\nasync def f():\n    time.sleep(1)\n",
            "ASYNC251",
        ),
    ],
)
def test_forbidden_pattern_is_reported(tmp_path: Path, name: str, source: str, expected: str) -> None:
    assert expected in codes_for(tmp_path, source), name


def test_clean_async_code_passes(tmp_path: Path) -> None:
    source = (
        "import asyncio\n\n\n"
        "async def f(queue: asyncio.Queue[int]) -> int:\n"
        "    async with asyncio.timeout(5):\n"
        "        return await queue.get()\n"
    )
    assert codes_for(tmp_path, source) == set()
