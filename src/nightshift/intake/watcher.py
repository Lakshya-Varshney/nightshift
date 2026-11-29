"""A polling watcher for ./landing. Polling, not inotify: bind mounts on Windows emit no events.

A file is handed out only when its size and modification time are the same on two consecutive
polls. Otherwise a file that is still being copied in would look like the truncated-file
scenario. A file that changes after it was handed out (same name, new bytes) is handed out
again; ingest keeps both versions as separate receipts.
"""

from __future__ import annotations

from pathlib import Path

IGNORED_SUFFIXES = (".part", ".tmp", ".crdownload")


class LandingWatcher:
    def __init__(self, directory: Path) -> None:
        self._directory = directory
        self._last: dict[str, tuple[int, int]] = {}
        self._handed_out: dict[str, tuple[int, int]] = {}

    def poll(self) -> list[Path]:
        """Files that have been stable for one full poll interval and are new or changed."""
        ready: list[Path] = []
        seen: set[str] = set()
        if not self._directory.is_dir():
            return ready
        for path in sorted(self._directory.iterdir()):
            if path.name.startswith(".") or path.name.endswith(IGNORED_SUFFIXES) or not path.is_file():
                continue
            if path.is_symlink():  # a link to a file outside the folder would be read as if it had landed here (D-029)
                continue
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            signature = (stat.st_size, stat.st_mtime_ns)
            seen.add(path.name)
            if self._handed_out.get(path.name) == signature:
                continue
            if self._last.get(path.name) == signature:
                self._handed_out[path.name] = signature
                ready.append(path)
            else:
                self._last[path.name] = signature
        for name in set(self._last) - seen:
            self._last.pop(name, None)
            self._handed_out.pop(name, None)
        return ready
