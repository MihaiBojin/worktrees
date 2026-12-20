"""The processes whose working directory is inside a worktree."""

from __future__ import annotations

import ctypes
import os
import sys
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


class _BSDInfo(ctypes.Structure):
    """`struct proc_bsdinfo` of <sys/proc_info.h>, the fields read here named."""

    _fields_ = (
        ("flags_status_xstatus_pid", ctypes.c_uint32 * 4),
        ("ppid", ctypes.c_uint32),
        ("ids", ctypes.c_uint32 * 7),
        ("comm", ctypes.c_char * 16),
        ("name", ctypes.c_char * 32),
        ("rest", ctypes.c_uint8 * 40),
    )


class _VnodePaths(ctypes.Structure):
    """`struct proc_vnodepathinfo`: the working directory, then the root."""

    _fields_ = (
        ("cdir_info", ctypes.c_uint8 * 152),
        ("cdir", ctypes.c_char * 1024),
        ("rdir", ctypes.c_uint8 * 1176),
    )


# proc_pidinfo flavours.
_PROC_PIDTBSDINFO = 3
_PROC_PIDVNODEPATHINFO = 9


def _from_libproc() -> Iterator[Process]:
    """What `lsof -d cwd` reads on macOS, without starting it."""
    lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    # Room for processes started between the count and the listing.
    pids = (ctypes.c_int * (lib.proc_listallpids(None, 0) + 64))()
    count = lib.proc_listallpids(pids, ctypes.sizeof(pids))
    if count <= 0:
        raise OSError(ctypes.get_errno(), "proc_listallpids failed")
    info, paths = _BSDInfo(), _VnodePaths()
    for pid in pids[:count]:
        # A short answer is another user's process, or one that has exited.
        if all(
            lib.proc_pidinfo(pid, flavour, 0, ctypes.byref(into), ctypes.sizeof(into))
            == ctypes.sizeof(into)
            for flavour, into in (
                (_PROC_PIDTBSDINFO, info),
                (_PROC_PIDVNODEPATHINFO, paths),
            )
        ):
            name = os.fsdecode(info.name or info.comm)
            yield pid, info.ppid, name, os.fsdecode(paths.cdir)


def standing_in(paths: list[str]) -> dict[str, list[tuple[int, str]]]:
    """Each path that holds a process's working directory, with the pid and
    command name of every process there.

    This process and those above it are left out: they stand where the
    caller does. A process belongs to the deepest path that holds it.
    Raises OSError when the processes cannot be listed.
    """
    if os.path.exists("/proc/self/cwd"):
        table = list(_from_proc())
    elif sys.platform == "darwin":
        table = list(_from_libproc())
    else:
        raise OSError("no /proc and no libproc here")
    parents = {pid: parent for pid, parent, _, _ in table}
    # Both readers skip what they cannot read, so a sandbox that hides every
    # process would read as nobody anywhere.
    if os.getpid() not in parents:
        raise OSError("this process is not in the listing")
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
