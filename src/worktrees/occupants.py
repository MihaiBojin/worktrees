"""The processes whose working directory is inside a worktree."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Iterator

# pid, parent pid, command name, working directory.
Process = tuple[int, int, str, str]


def _from_proc() -> Iterator[Process]:
    for entry in os.scandir("/proc"):
        if not entry.name.isdigit():
            continue
        try:
            cwd = os.readlink(f"/proc/{entry.name}/cwd")
            with open(f"/proc/{entry.name}/stat") as stat:
                line = stat.read()
        except OSError:
            # Another user's process, or one that exited since the listing.
            continue
        # `pid (name) state ppid ...`, and the name may hold `)` and spaces.
        name, rest = line[line.index("(") + 1 :].rsplit(")", 1)
        yield int(entry.name), int(rest.split()[1]), name, cwd


def _from_lsof() -> Iterator[Process]:
    # shortcut: with no lsof, or one that hangs, no worktree reads as in
    # use; warn once a platform without /proc is seen to lack it.
    try:
        listing = subprocess.run(
            # macOS keeps it in /usr/sbin, which a trimmed PATH leaves out.
            [
                shutil.which("lsof") or "/usr/sbin/lsof",
                "-w",
                "-a",
                "-d",
                "cwd",
                "-FpRcn",
            ],
            # lsof inherits this directory, and would stand where gw does.
            cwd="/",
            capture_output=True,
            text=True,
            errors="replace",
            timeout=10,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return
    pid = parent = 0
    name = ""
    for line in listing.splitlines():
        kind, value = line[:1], line[1:]
        if kind == "p":
            pid, parent, name = int(value), 0, ""
        elif kind == "R":
            parent = int(value)
        elif kind == "c":
            name = value
        elif kind == "n":
            yield pid, parent, name, value


def standing_in(paths: list[str]) -> dict[str, list[tuple[int, str]]]:
    """Each path that holds a process's working directory, with the pid and
    command name of every process there.

    This process and those above it are left out: they stand where the
    caller does. A process belongs to the deepest path that holds it.
    """
    listed = _from_proc() if os.path.exists("/proc/self/cwd") else _from_lsof()
    table = list(listed)
    parents = {pid: parent for pid, parent, _, _ in table}
    mine: set[int] = set()
    pid = os.getpid()
    while pid and pid not in mine:
        mine.add(pid)
        pid = parents.get(pid, 0)
    # Both listings give a directory with its symlinks resolved.
    roots = sorted(((os.path.realpath(p), p) for p in paths), reverse=True)
    found: dict[str, list[tuple[int, str]]] = {}
    for pid, _, name, cwd in table:
        if pid in mine:
            continue
        for root, path in roots:
            if cwd == root or cwd.startswith(root + os.sep):
                found.setdefault(path, []).append((pid, name))
                break
    return found
