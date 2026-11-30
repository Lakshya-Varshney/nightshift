"""Every relative link, and every backticked repository path, in the tracked markdown files must point at something that exists."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

LINK = re.compile(r"\]\(([^)\s]+)\)")
PATH = re.compile(
    r"`((?:src|docs|db|tests|traces|results|scripts|design|web|traps|docker)/[A-Za-z0-9_./\-\[\]]+"
    r"\.(?:py|md|sql|mjs|ts|tsx|json|jsonl|ps1|cjs|html|css|txt|yml))`"
)


def tracked() -> list[str]:
    done = subprocess.run(["git", "ls-files"], capture_output=True, text=True, check=True)
    return done.stdout.split()


def test_every_relative_link_and_repository_path_in_the_docs_exists() -> None:
    files = tracked()
    present = set(files)
    missing: list[str] = []
    for name in (f for f in files if f.endswith(".md") and not f.startswith("traps/pack/")):
        text = Path(name).read_text(encoding="utf-8", errors="ignore")
        for target in LINK.findall(text):
            if target.startswith(("http", "mailto:", "#")):
                continue
            relative = target.split("#")[0]
            if relative and not (Path(name).parent / relative).exists():
                missing.append(f"{name}: link {target}")
        for ref in PATH.findall(text):
            if "[" in ref or "<" in ref:
                continue
            if ref not in present and ("web/" + ref) not in present and not Path(ref).exists():
                missing.append(f"{name}: path {ref}")
    assert missing == [], "\n".join(missing)
