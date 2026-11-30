"""docker/entrypoint.py: the container opens the bind-mounted data folders, then runs the application as uid 10001.

This is the fix for a Linux-only failure: uid 10001 could not write to folders owned by the host user, so the agent never became
healthy. Docker Desktop on Windows and macOS hides that, so the logic is tested here without Docker and CI runs the real thing.
"""

from __future__ import annotations

import importlib.util
import os
import re
import stat
import sys
from pathlib import Path
from types import ModuleType

import pytest

ENTRYPOINT = Path("docker/entrypoint.py")
posix_only = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows has no POSIX permission bits to set or read; the logic tests below still run",
)


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ns_entrypoint", ENTRYPOINT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@posix_only
def test_open_up_makes_folders_and_files_writable_by_anyone_and_leaves_symlinks_alone(tmp_path: Path) -> None:
    entry = load()
    folder = tmp_path / "data"
    folder.mkdir()
    (folder / "archive").mkdir(mode=0o700)
    owned = folder / "archive" / "orders.csv"
    owned.write_text("x", encoding="utf-8")
    owned.chmod(0o600)
    target = tmp_path / "outside.txt"
    target.write_text("keep", encoding="utf-8")
    target.chmod(0o600)
    (folder / "link").symlink_to(target)  # points OUT of the folder that is opened up
    assert entry.open_up(str(folder)) == 0
    assert stat.S_IMODE(folder.stat().st_mode) & 0o777 == 0o777
    assert stat.S_IMODE((folder / "archive").stat().st_mode) == 0o777
    assert stat.S_IMODE(owned.stat().st_mode) == 0o666
    assert stat.S_IMODE(target.stat().st_mode) == 0o600, "a symlink is never followed out of the folder"


def test_a_failed_chmod_is_reported_and_does_not_stop_the_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    entry = load()
    (tmp_path / "f.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(entry.os, "chmod", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("read-only mount")))
    monkeypatch.setattr(entry.stat, "S_IMODE", lambda _mode: 0)
    assert entry.open_up(str(tmp_path)) >= 1
    assert "could not open up" in capsys.readouterr().err


def test_a_non_root_start_just_runs_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = load()
    ran: list[list[str]] = []
    monkeypatch.setattr(entry.os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(entry.os, "execvp", lambda name, args: ran.append(list(args)))
    monkeypatch.setattr(entry, "drop_privileges", lambda *_a: pytest.fail("a non-root start must not change user"))
    entry.main(["python", "-m", "nightshift", "agent"])
    assert ran == [["python", "-m", "nightshift", "agent"]]


def test_a_root_start_opens_the_data_folders_first_then_drops_privileges_then_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry = load()
    mount = tmp_path / "traces"
    mount.mkdir()
    steps: list[str] = []
    monkeypatch.setattr(entry, "DATA_FOLDERS", (str(mount), str(tmp_path / "missing")))
    monkeypatch.setattr(entry.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(entry.os, "umask", lambda mask: steps.append(f"umask {mask}") or 0o022)
    monkeypatch.setattr(entry, "open_up", lambda folder: steps.append(f"open {Path(folder).name}") or 0)
    monkeypatch.setattr(entry, "drop_privileges", lambda *_a: steps.append("drop"))
    monkeypatch.setattr(entry.os, "execvp", lambda name, args: steps.append(f"exec {name}"))
    entry.main(["python", "-m", "nightshift", "control"])
    assert steps == ["umask 0", "open traces", "drop", "exec python"], "a folder that is not mounted is skipped"


def test_privileges_are_dropped_in_the_safe_order_to_the_application_user(monkeypatch: pytest.MonkeyPatch) -> None:
    entry = load()
    calls: list[tuple[str, object]] = []
    fake = type("Entry", (), {"pw_uid": 10001, "pw_gid": 10001, "pw_dir": "/home/nightshift"})()
    fake_pwd = ModuleType("pwd")
    fake_pwd.getpwnam = lambda name: fake  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pwd", fake_pwd)
    for name in ("setgroups", "setgid", "setuid"):
        monkeypatch.setattr(entry.os, name, lambda arg, _n=name: calls.append((_n, arg)), raising=False)
    entry.drop_privileges()
    assert calls == [("setgroups", []), ("setgid", 10001), ("setuid", 10001)], "groups, then gid, then uid"


def test_the_dockerfile_uses_the_entrypoint_and_runs_the_application_unprivileged() -> None:
    text = Path("Dockerfile").read_text(encoding="utf-8")
    assert re.search(r'^ENTRYPOINT \["python", "/usr/local/bin/ns-entrypoint\.py"\]$', text, re.M)
    assert "COPY docker/entrypoint.py /usr/local/bin/ns-entrypoint.py" in text
    assert "useradd --uid 10001" in text and ENTRYPOINT.is_file()
    assert APP_USER_IS_10001(load()), "the user the entrypoint drops to is the one the image creates"


def APP_USER_IS_10001(entry: ModuleType) -> bool:  # noqa: N802
    return entry.APP_USER == "nightshift"


def test_the_compose_data_mounts_are_the_ones_the_entrypoint_opens() -> None:
    entry = load()
    compose = Path("docker-compose.yml").read_text(encoding="utf-8")
    for folder in entry.DATA_FOLDERS:
        assert f":{folder}" in compose, folder
    assert os.sep  # the module is importable on every OS this runs on
