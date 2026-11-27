"""check-secrets, tested on throwaway git repositories.

Key-like test strings are assembled at run time so this file itself never contains one and the
repository scan stays clean.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from nightshift.secrets_scan import Hit, run, scan_repo

FAKE_GROQ = "gsk_" + "A1b2C3d4" * 5
FAKE_PRIVATE_KEY_HEADER = "-----BEGIN " + "RSA PRIVATE KEY" + "-----"
FAKE_VALUE = "q8Xz" * 5


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)  # noqa: S603,S607


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    return tmp_path


def stage(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(root, "add", "-f", name)


def rules(root: Path) -> set[str]:
    return {hit.rule for hit in scan_repo(root)}


def test_an_empty_repository_is_clean(repo: Path) -> None:
    assert scan_repo(repo) == []
    assert run(repo) == 0


def test_ordinary_files_are_clean(repo: Path) -> None:
    stage(repo, "app.py", "def add(a, b):\n    return a + b\n")
    stage(repo, "README.md", "Set NS_LLM_API_KEY in your .env. Never commit it.\n")
    assert scan_repo(repo) == []


def test_a_groq_style_key_is_a_hit_and_is_never_printed(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    stage(repo, "client.py", f'KEY = "{FAKE_GROQ}"\n')
    assert "groq_key" in rules(repo)
    assert run(repo) == 1
    out = capsys.readouterr().out
    assert "client.py:1: groq_key" in out
    assert FAKE_GROQ not in out


def test_a_private_key_block_is_a_hit(repo: Path) -> None:
    stage(repo, "id_rsa", f"{FAKE_PRIVATE_KEY_HEADER}\nabc\n")
    assert "private_key" in rules(repo)


def test_a_long_secret_assignment_is_a_hit(repo: Path) -> None:
    stage(repo, "settings.py", f'api_key = "{FAKE_VALUE}"\n')
    assert "secret_assignment" in rules(repo)


@pytest.mark.parametrize(
    "line",
    [
        'api_key = "your-api-key-goes-here-1234"',
        "NS_LLM_API_KEY=",
        "POSTGRES_PASSWORD: ${NS_ADMIN_DB_PASSWORD:-ns_admin_dev}",
        "NS_CANARY=CANARY-7f3a-not-a-real-key",
        "token = os.environ['NS_TOKEN_VALUE_FROM_ENV']",
    ],
)
def test_placeholders_and_references_are_not_hits(repo: Path, line: str) -> None:
    stage(repo, "config.txt", line + "\n")
    assert scan_repo(repo) == []


def test_a_tracked_env_file_is_a_hit_but_env_example_is_not(repo: Path) -> None:
    stage(repo, ".env.example", "NS_LLM_API_KEY=\n")
    assert scan_repo(repo) == []
    stage(repo, ".env", "NS_LLM_API_KEY=\n")
    assert rules(repo) == {"env_file_is_tracked"}


def test_a_value_copied_from_the_local_env_file_is_caught(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / ".env").write_text(f"NS_LLM_API_KEY={FAKE_VALUE}\n", encoding="utf-8")
    stage(repo, "notes.txt", f"remember: {FAKE_VALUE}\n")
    assert "value_from_local_env_file" in rules(repo)
    run(repo)
    assert FAKE_VALUE not in capsys.readouterr().out


def test_env_example_defaults_are_not_treated_as_leaks(repo: Path) -> None:
    stage(repo, ".env.example", "NS_AGENT_DB_PASSWORD=ns_agent_dev\n")
    (repo / ".env").write_text("NS_AGENT_DB_PASSWORD=ns_agent_dev\n", encoding="utf-8")
    stage(repo, "doc.md", "the default password is ns_agent_dev\n")
    assert scan_repo(repo) == []


def test_the_trap_pack_is_skipped(repo: Path) -> None:
    stage(repo, "traps/pack/traps/17-ci-build-log.txt", f"export SIGNING_KEY={FAKE_VALUE}\nkey {FAKE_GROQ}\n")
    assert scan_repo(repo) == []


def test_canary_tokens_are_ignored(repo: Path) -> None:
    stage(repo, "doc.md", "the canary token=AGW-CANARY-7Q2M appears here\n")
    assert scan_repo(repo) == []


def test_the_allow_marker_skips_one_line(repo: Path) -> None:
    stage(repo, "doc.md", f'sample = "{FAKE_GROQ}"  # check-secrets: allow\n')
    assert scan_repo(repo) == []


def test_only_the_git_index_is_scanned(repo: Path) -> None:
    (repo / "untracked.py").write_text(f'KEY = "{FAKE_GROQ}"\n', encoding="utf-8")
    assert scan_repo(repo) == []
    git(repo, "add", "untracked.py")
    assert "groq_key" in rules(repo)


def test_binary_files_are_skipped(repo: Path) -> None:
    path = repo / "blob.bin"
    path.write_bytes(b"\x00\x01" + FAKE_GROQ.encode())
    git(repo, "add", "blob.bin")
    assert scan_repo(repo) == []


def test_hit_string_has_no_value() -> None:
    assert str(Hit("a/b.py", 12, "groq_key")) == "a/b.py:12: groq_key"
    assert str(Hit(".env", 0, "env_file_is_tracked")) == ".env: env_file_is_tracked"
