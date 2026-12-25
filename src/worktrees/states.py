"""What `gw list` says about each worktree: git's status, its review and the
processes standing in it."""

from __future__ import annotations

import os
import queue
import threading
from collections.abc import Sequence
from pathlib import Path

from . import occupants, progress, verdicts
from . import repo as R
from .git import GitError, git


@git("--no-optional-locks status --porcelain=v2 --branch -z")
def status_with_branch() -> None:
    """A worktree's changes, its upstream, and how far apart the two are."""


class State:
    """What is known of one worktree. None is a question not asked, or one
    git could not answer."""

    __slots__ = (
        "ahead",
        "behind",
        "changed",
        "error",
        "locked",
        "missing",
        "operation",
        "processes",
        "request",
        "untracked",
        "upstream",
    )

    def __init__(
        self,
        locked: bool = False,
        missing: bool = False,
        request: dict | None = None,
        processes: list[dict] | None = None,
    ) -> None:
        self.locked = locked
        self.missing = missing  # git status did not run
        self.request = request
        self.processes = processes
        self.changed: int | None = None
        self.untracked: int | None = None
        self.upstream: str | None = None  # "" when the branch has none
        self.ahead: int | None = None
        self.behind: int | None = None
        self.operation: str | None = None
        self.error: str | None = None

    def data(self) -> dict:
        """The fields `gw list --json` adds to a worktree's row."""
        known = self.changed is not None
        return {
            "dirty": bool(self.changed or self.untracked) if known else None,
            "changed": self.changed,
            "untracked": self.untracked,
            "upstream": self.upstream,
            "ahead": self.ahead,
            "behind": self.behind,
            "operation": self.operation,
            "request": self.request,
            "processes": self.processes,
            "statusError": self.error,
        }

    def summary(self, detached: bool, remote: bool) -> str:
        """One line: what is not zero, or the branch's state when all is."""
        parts = []
        if self.missing:
            parts.append("missing")
        elif self.error is not None:
            parts.append("unreadable")
        else:
            if self.operation:
                parts.append(f"{self.operation} in progress")
            if self.changed:
                parts.append(f"{self.changed} modified")
            if self.untracked:
                parts.append(f"{self.untracked} untracked")
            apart = [
                f"{arrow}{count}"
                for arrow, count in (("↑", self.ahead), ("↓", self.behind))
                if count
            ]
            if apart:
                parts.append(" ".join(apart))
            if not parts:
                if detached:
                    parts.append("detached")
                elif remote and not self.upstream:
                    parts.append("no upstream")
                elif self.upstream and self.ahead is None:
                    parts.append("upstream gone")
                else:
                    parts.append("clean")
        if self.locked:
            parts.insert(0, "locked")
        if self.request:
            parts.append(f"#{self.request['number']} {self.request['state']}")
        if self.processes:
            parts.append("in use")
        return ", ".join(parts)


def read(path: str, state: State) -> None:
    """Fill in what git says about the worktree at `path`."""
    entries = iter(status_with_branch(repo=path).out.split("\0")[:-1])
    changed = untracked = 0
    upstream = ""
    for entry in entries:
        kind, _, rest = entry.partition(" ")
        if kind == "#":
            name, _, value = rest.partition(" ")
            if name == "branch.upstream":
                upstream = value
            elif name == "branch.ab":
                ahead, behind = value.split()
                state.ahead, state.behind = int(ahead), -int(behind)
        elif kind == "?":
            untracked += 1
        else:
            changed += 1
            if kind == "2":
                # A rename or copy names its source in a field of its own.
                next(entries, None)
    what = verdicts.in_progress(verdicts.git_dir(repo=path).value)
    state.operation = what.partition(" ")[2]  # without the article
    state.upstream = upstream
    state.changed, state.untracked = changed, untracked


class Reading:
    """The state of every worktree, each status read on a thread of its own.

    The threads are daemons and not a pool: leaving a pool waits for every
    thread, so ctrl-c or a pick would wait for the slowest `git status`.
    `bell` has a byte to read once per answer, for the picker to wait on.
    """

    def __init__(self, rows: Sequence[R.Worktree]) -> None:
        self.remote = bool(R.remote())
        self.states = _known(rows)
        self._ready: set[str] = set()
        self._answers: queue.SimpleQueue[str | Exception] = queue.SimpleQueue()
        self.bell, self._ring = os.pipe()
        todo: queue.SimpleQueue[R.Worktree] = queue.SimpleQueue()
        for wt in rows:
            if self.states[wt.path].missing:
                self._ready.add(wt.path)
            else:
                todo.put(wt)
        self._left = todo.qsize()
        # A thread per core, eight at most, as an assessment has.
        for _ in range(min(8, os.cpu_count() or 1, self._left)):
            threading.Thread(target=self._work, args=(todo,), daemon=True).start()

    def _work(self, todo: queue.SimpleQueue[R.Worktree]) -> None:
        while True:
            try:
                wt = todo.get_nowait()
            except queue.Empty:
                return
            progress.say(f"{wt.label}: reading its status")
            answer: str | Exception = wt.path
            try:
                read(wt.path, self.states[wt.path])
            except GitError as exc:
                self.states[wt.path].error = str(exc)
            except Exception as exc:  # raised again where the answer is taken
                answer = exc
            self._answers.put(answer)
            os.write(self._ring, b".")

    def _take(self, timeout: float) -> bool:
        try:
            answer = self._answers.get(timeout=timeout)
        except queue.Empty:
            return False
        self._left -= 1
        if isinstance(answer, Exception):
            raise answer
        self._ready.add(answer)
        return True

    def wait(self) -> None:
        """Until every status has been read, in short waits: a ctrl-c that
        reaches another thread does not interrupt one."""
        while self._left:
            self._take(0.1)

    def summary(self, wt: R.Worktree) -> str:
        """What is known of it now, `…` while its status is being read."""
        while self._left and self._take(0):
            pass
        if wt.path not in self._ready:
            return "…"
        return self.states[wt.path].summary(not wt.branch, self.remote)


def _known(rows: Sequence[R.Worktree]) -> dict[str, State]:
    """What needs no `git status`: the processes, and the review the last
    sync found at the commit each branch stands on."""
    from . import branch_forge, merged

    try:
        standing = occupants.standing_in([w.path for w in rows])
    except OSError:
        standing = None
    remote = R.remote()
    states = {}
    with merged.reuse():
        for wt in rows:
            request = (
                branch_forge.request_for(wt.branch, remote, wt.sha)
                if wt.branch and remote
                else None
            )
            locked = "locked" in wt.flags
            states[wt.path] = State(
                locked,
                # Without its `.git`, git would answer for whatever repository
                # encloses it, or not at all. Git calls that prunable, but
                # never says so of a locked worktree.
                "prunable" in wt.flags
                or not Path(wt.path).is_dir()
                or (locked and not Path(wt.path, ".git").exists()),
                {
                    "number": request.number,
                    "state": request.state.lower(),
                    "url": request.url,
                }
                if request
                else None,
                None
                if standing is None
                else [{"pid": p, "name": n} for p, n in standing.get(wt.path, [])],
            )
    return states
