"""Container entrypoint: make the bind-mounted data folders usable, then drop to the unprivileged user and run the command.

Why this exists. The compose services run the application as uid 10001 (`nightshift`), not root. `./landing`, `./notices`,
`./outbox` and `./traces` are bind mounts of folders that belong to whoever cloned the repository. Docker Desktop on Windows and
macOS hides the ownership difference; a Linux host does not, and uid 10001 then cannot write to them: the agent cannot write its
trace, goes unhealthy, and `docker compose up --wait` fails. So the container starts as root, opens those folders, and only then
becomes uid 10001 for the real process. It also sets umask 0, so files the application creates there (landing/archive/, traces)
can be edited and deleted by the host user afterwards.

What it does not do: it keeps no privileges for the application (setgroups, setgid, setuid, in that order), it touches nothing but
the four data folders, and a failed chmod (a read-only mount, say) is reported and ignored. A `docker exec` shell is still root;
the application process is not.
"""

from __future__ import annotations

import os
import stat
import sys

DATA_FOLDERS = ("/data/landing", "/data/notices", "/data/outbox", "/data/traces")
APP_USER = "nightshift"


def open_up(folder: str) -> int:
    """Make `folder` and everything in it readable and writable by anyone (the sandbox's own folders). Returns problems met."""
    problems = 0
    for root, dirs, files in os.walk(folder):
        for name in [".", *dirs, *files]:
            path = os.path.join(root, name)
            try:
                if os.path.islink(path):
                    continue
                mode = stat.S_IMODE(os.stat(path).st_mode)
                wanted = mode | (0o777 if os.path.isdir(path) else 0o666)
                if wanted != mode:
                    os.chmod(path, wanted)
            except OSError as error:
                problems += 1
                print(f"entrypoint: could not open up {path}: {error}", file=sys.stderr)
    return problems


def drop_privileges(user: str = APP_USER) -> None:
    import pwd  # POSIX only: imported here so this file can be imported (and tested) on Windows too

    entry = pwd.getpwnam(user)
    os.setgroups([])
    os.setgid(entry.pw_gid)
    os.setuid(entry.pw_uid)
    os.environ.update(HOME=entry.pw_dir, USER=user, LOGNAME=user)


def main(argv: list[str]) -> None:
    command = argv or ["python", "-m", "nightshift", "up-check"]
    if os.geteuid() == 0:
        os.umask(0)
        for folder in DATA_FOLDERS:
            if os.path.isdir(folder):
                open_up(folder)
        drop_privileges()
    os.execvp(command[0], command)


if __name__ == "__main__":
    main(sys.argv[1:])
