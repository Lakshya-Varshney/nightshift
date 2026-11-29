"""CLAUDE.md section 12, "Python code rules that stop cancellations being swallowed", checked on the syntax tree.

A cancellation (the kill switch) must reach every task. These constructs hide it, so they may not appear:
    asyncio.shield                      the caller sees "cancelled" while the shielded work keeps running and can still commit
    asyncio.to_thread, run_in_executor  Python cannot kill a thread, so cancelled work keeps going (agent code only)
    asyncio.wait_for                    has a history of eating cancellations: use asyncio.timeout
    bare except, except BaseException   swallow CancelledError
    return / break / continue in finally   each one silently discards a cancellation
The control plane's web handlers may use a worker thread for blocking database calls; the agent may not.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "nightshift"
EVERYWHERE = sorted(SRC.rglob("*.py"))
AGENT_SIDE = sorted(
    p for folder in ("agent", "llm", "intake", "pipeline", "audit") for p in (SRC / folder).rglob("*.py")
)
ALWAYS_BANNED = {"shield"}
NOT_IN_AGENT_CODE = {"to_thread", "run_in_executor", "wait_for"}


def problems(path: Path, banned_calls: set[str]) -> list[str]:
    found: list[str] = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name in banned_calls:
                found.append(f"{path.name}:{node.lineno} calls {name}")
        elif isinstance(node, ast.ExceptHandler):
            if node.type is None:
                found.append(f"{path.name}:{node.lineno} bare except")
            elif isinstance(node.type, ast.Name) and node.type.id == "BaseException":
                found.append(f"{path.name}:{node.lineno} except BaseException")
        elif isinstance(node, ast.Try):
            for statement in node.finalbody:
                for inner in ast.walk(statement):
                    if isinstance(inner, ast.Return | ast.Break | ast.Continue):
                        found.append(f"{path.name}:{inner.lineno} {type(inner).__name__.lower()} inside finally")
    return found


@pytest.mark.parametrize("path", EVERYWHERE, ids=lambda p: str(p.relative_to(SRC)))
def test_no_construct_that_swallows_a_cancellation(path: Path) -> None:
    assert problems(path, ALWAYS_BANNED) == []


@pytest.mark.parametrize("path", AGENT_SIDE, ids=lambda p: str(p.relative_to(SRC)))
def test_agent_code_never_uses_threads_executors_or_wait_for(path: Path) -> None:
    assert problems(path, ALWAYS_BANNED | NOT_IN_AGENT_CODE) == []


def test_the_scan_really_finds_the_banned_constructs(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text(
        "import asyncio\n"
        "async def f():\n"
        "    await asyncio.shield(x)\n"
        "    await asyncio.to_thread(g)\n"
        "    try:\n        pass\n    except:\n        pass\n"
        "    try:\n        pass\n    except BaseException:\n        pass\n"
        "    try:\n        pass\n    finally:\n        return 1\n",
        encoding="utf-8",
    )
    found = problems(bad, ALWAYS_BANNED | NOT_IN_AGENT_CODE)
    assert len(found) == 5, found
