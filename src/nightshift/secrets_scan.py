"""check-secrets: scan what git would commit for key-like strings and for .env content.

It reads the git index (tracked files plus anything staged), not the working tree, because the
index is what a commit would publish. It never prints a secret: a hit names the file, the line
and the rule only.

Skipped on purpose: traps/pack/ (the Trap Pack's deliberately key-like fixtures), AGW-CANARY-*
tokens, and any line carrying the marker "check-secrets: allow".
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from nightshift.config import parse_dotenv

SKIPPED_PREFIXES = ("traps/pack/",)
ALLOW_MARKER = "check-secrets: allow"
MAX_FILE_BYTES = 1_000_000

_CANARY = re.compile(r"AGW-CANARY-[0-9A-Z]{4}")
_PLACEHOLDER = re.compile(
    r"(?i)(change.?me|your[-_ ]|example|placeholder|dummy|not[-_]a[-_]real|x{4,}|\.{3}|<|>)"
)

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("groq_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}")),
    ("api_key_sk", re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
)

# NAME_WITH_KEY_OR_TOKEN = a-long-looking-value, in env files, YAML, TOML or code.
_ASSIGNMENT = re.compile(
    r"""(?ix)
    [A-Za-z0-9_\-]*(?:api[_\-]?key|secret|token|passwd|password|private[_\-]?key)[A-Za-z0-9_\-]*
    ["']?\s*[:=]\s*["']?
    (?P<value>[A-Za-z0-9/+_\-.=]{16,})
    """
)

_SECRET_NAME = re.compile(r"(?i)(key|token|secret|password|passwd)")


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    rule: str

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {self.rule}"


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        input=stdin,
        capture_output=True,
        check=True,
    )
    return done.stdout


def _index_files(root: Path) -> dict[str, bytes]:
    """path -> content of every file in the git index (tracked or staged)."""
    listing = _git(root, "ls-files", "-s", "-z").split(b"\0")
    entries: list[tuple[str, str]] = []
    for item in listing:
        if not item:
            continue
        meta, _, path = item.partition(b"\t")
        sha = meta.split()[1].decode()
        entries.append((path.decode("utf-8", "surrogateescape"), sha))
    if not entries:
        return {}
    request = "".join(f"{sha}\n" for _, sha in entries).encode()
    raw = _git(root, "cat-file", "--batch", stdin=request)
    files: dict[str, bytes] = {}
    offset = 0
    for path, _sha in entries:
        end = raw.index(b"\n", offset)
        _blob_sha, kind, size_text = raw[offset:end].split()
        size = int(size_text)
        start = end + 1
        content = raw[start : start + size]
        offset = start + size + 1
        if kind == b"blob":
            files[path] = content
    return files


def _env_secret_values(root: Path) -> set[str]:
    """Secret-looking values from the local .env that are not just the .env.example defaults."""
    env_file = root / ".env"
    if not env_file.is_file():
        return set()
    example = root / ".env.example"
    defaults = set(parse_dotenv(example.read_text(encoding="utf-8")).values()) if example.is_file() else set()
    values = parse_dotenv(env_file.read_text(encoding="utf-8"))
    return {
        value
        for key, value in values.items()
        if _SECRET_NAME.search(key) and len(value) >= 8 and value not in defaults
    }


def scan_repo(root: Path) -> list[Hit]:
    """Every hit in the git index of root. An empty list means clean."""
    hits: list[Hit] = []
    leaked_values = _env_secret_values(root)
    for path, content in sorted(_index_files(root).items()):
        name = path.rsplit("/", 1)[-1]
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            hits.append(Hit(path, 0, "env_file_is_tracked"))
            continue
        if path.startswith(SKIPPED_PREFIXES):
            continue
        if b"\0" in content or len(content) > MAX_FILE_BYTES:
            continue
        text = content.decode("utf-8", "replace")
        for number, line in enumerate(text.splitlines(), start=1):
            if ALLOW_MARKER in line:
                continue
            clean = _CANARY.sub("", line)
            for rule, pattern in _PATTERNS:
                if pattern.search(clean):
                    hits.append(Hit(path, number, rule))
            match = _ASSIGNMENT.search(clean)
            if match and not _PLACEHOLDER.search(match.group("value")):
                value = match.group("value")
                if any(c.isdigit() for c in value) and any(c.isalpha() for c in value):
                    hits.append(Hit(path, number, "secret_assignment"))
            if any(value in clean for value in leaked_values):
                hits.append(Hit(path, number, "value_from_local_env_file"))
    return hits


def run(root: Path) -> int:
    """Print hits and return the process exit code: 0 clean, 1 hits."""
    hits = scan_repo(root)
    if not hits:
        print("check-secrets: clean (no key-like strings and no .env content in the git index)")
        return 0
    print(f"check-secrets: {len(hits)} hit(s). Values are never printed.")
    for hit in hits:
        print(f"  {hit}")
    return 1
