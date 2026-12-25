"""The STATUS column of `gw list`, and the picker that fills it in."""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pty
import select
import shutil
import signal
import struct
import subprocess
import termios
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import PATH, argv, env_for

from worktrees import branch_forge, occupants, pick, states
from worktrees import repo as R


def listed(world, *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv("gw", "list", *flags),
        cwd=world.repo,
        capture_output=True,
        text=True,
        env=env_for(world),
        stdin=subprocess.DEVNULL,
    )


def rows(world) -> dict[str, dict]:
    p = listed(world, "--json")
    assert p.returncode == 0, p.stderr
    return {
        Path(row["path"]).parent.name: row for row in json.loads(p.stdout)["worktrees"]
    }


def statuses(world) -> dict[str, str]:
    """The STATUS cell of each linked worktree in `gw list --table`."""
    p = listed(world, "--table")
    assert p.returncode == 0, p.stderr
    head, *body = p.stdout.splitlines()
    start, end = head.index("STATUS"), head.index("PATH")
    return {Path(ln[end:]).parent.name: ln[start:end].strip() for ln in body}


def test_each_status_says_what_is_not_zero(world) -> None:
    remote = world.root / "origin.git"
    world.git("clone", "--quiet", "--bare", str(world.repo), str(remote))
    world.git("remote", "add", "origin", str(remote))
    world.git("fetch", "--quiet", "origin")

    edited = world.worktree("edited")
    (edited / "README").rename(edited / "MOVED")
    world.git("add", "-A", at=edited)
    (edited / "has space\nand line").write_text("x")
    apart = world.worktree("apart")
    world.commit("theirs", at=apart)
    world.git("push", "--quiet", "--set-upstream", "origin", "apart", at=apart)
    world.git("reset", "--quiet", "--hard", "HEAD^", at=apart)
    world.commit("ours", at=apart)
    level = world.worktree("level")
    world.git("push", "--quiet", "--set-upstream", "origin", "level", at=level)
    gone = world.worktree("gone")
    world.git("push", "--quiet", "--set-upstream", "origin", "gone", at=gone)
    world.git("update-ref", "-d", "refs/remotes/origin/gone")
    world.git("checkout", "--quiet", "--detach", at=world.worktree("detached"))
    world.worktree("local")
    held = world.worktree("held")
    (held / "README").write_text("edited")
    world.git("worktree", "lock", str(held))
    world.git("worktree", "lock", str(world.worktree("idle")))
    # Inside the main checkout, whose status git would give for it.
    lost = world.repo / "lost" / "repo"
    world.git("worktree", "add", "--quiet", "-b", "lost", str(lost))
    world.git("worktree", "lock", str(lost))
    (lost / ".git").unlink()
    shutil.rmtree(world.worktree("missing"))
    # Its directory is there and its `.git` is not.
    (world.worktree("unlinked") / ".git").unlink()
    merging = world.worktree("merging")
    gitdir = world.git("rev-parse", "--absolute-git-dir", at=merging).strip()
    (Path(gitdir) / "MERGE_HEAD").write_text(world.git("rev-parse", "HEAD"))

    found = statuses(world)
    found.pop(world.repo.parent.name)
    assert found == {
        "edited": "1 modified, 1 untracked",
        "apart": "↑1 ↓1",
        "level": "clean",
        "gone": "upstream gone",
        "detached": "detached",
        "local": "no upstream",
        "held": "locked, 1 modified",
        "idle": "locked, no upstream",
        "lost": "locked, missing",
        "missing": "missing",
        "unlinked": "missing",
        "merging": "merge in progress",
    }

    data = rows(world)
    fields = ("dirty", "changed", "untracked", "upstream", "ahead", "behind")
    assert {
        name: tuple(data[name][f] for f in (*fields, "operation"))
        for name in ("edited", "apart", "gone", "held", "lost", "merging")
    } == {
        "edited": (True, 1, 1, "", None, None, ""),
        "apart": (False, 0, 0, "origin/apart", 1, 1, ""),
        "gone": (False, 0, 0, "origin/gone", None, None, ""),
        "held": (True, 1, 0, "", None, None, ""),
        "lost": (None,) * 7,
        "merging": (False, 0, 0, "", None, None, "merge"),
    }
    assert data["level"]["statusError"] is None


def test_a_repository_without_a_remote_has_no_upstream_to_miss(world) -> None:
    world.worktree("one")
    assert statuses(world)["one"] == "clean"


def test_a_worktree_git_cannot_read_is_unreadable(world) -> None:
    broken = world.worktree("broken")
    gitdir = Path(world.git("rev-parse", "--absolute-git-dir", at=broken).strip())
    (gitdir / "index").write_text("not an index")
    assert statuses(world)["broken"] == "unreadable"
    row = rows(world)["broken"]
    assert row["dirty"] is None and "index" in row["statusError"]


def test_a_process_in_the_worktree_and_its_request_are_named(
    world, monkeypatch
) -> None:
    path = world.worktree("one")
    request = SimpleNamespace(number=41, state="OPEN", url="https://example.test/41")
    monkeypatch.setattr(R, "remote", lambda repo=None: "origin")
    monkeypatch.setattr(
        branch_forge,
        "request_for",
        lambda branch, remote, sha: request if branch == "one" else None,
    )
    with subprocess.Popen(["sleep", "60"], cwd=path) as proc:
        try:
            found = R.worktrees()
            reading = states.Reading(found)
            reading.wait()
        finally:
            proc.kill()
    [one] = [wt for wt in found if wt.branch == "one"]
    assert reading.summary(one) == "no upstream, #41 open, in use"
    data = reading.states[one.path].data()
    assert data["request"] == {
        "number": 41,
        "state": "open",
        "url": "https://example.test/41",
    }
    assert {"pid": proc.pid, "name": "sleep"} in data["processes"]


def test_processes_that_cannot_be_listed_are_null(world, monkeypatch) -> None:
    def unlisted(paths):
        raise OSError("no /proc")

    monkeypatch.setattr(occupants, "standing_in", unlisted)
    reading = states.Reading(R.worktrees())
    reading.wait()
    assert [s.data()["processes"] for s in reading.states.values()] == [None]


def test_an_unexpected_failure_reaches_the_caller(world, monkeypatch) -> None:
    def broken(path, state):
        raise ValueError("a status this version cannot parse")

    monkeypatch.setattr(states, "read", broken)
    with pytest.raises(ValueError, match="cannot parse"):
        states.Reading(R.worktrees()).wait()


def test_a_key_goes_before_a_status_that_arrived_with_it() -> None:
    keyboard, typed = os.pipe()
    bell, ring = os.pipe()
    try:
        os.write(typed, b"a")
        os.write(ring, b"..")
        keys = pick._keys(keyboard, bell=bell)
        assert [next(keys), next(keys)] == ["a", pick.REFRESH]
        assert not select.select([bell], [], [], 0)[0]
    finally:
        for fd in (keyboard, typed, bell, ring):
            os.close(fd)


def slow_git(world) -> dict[str, str]:
    """An environment whose `git status` never answers."""
    stubs = world.root / "stubs"
    stubs.mkdir()
    real = shutil.which("git", path=PATH)
    (stubs / "git").write_text(
        f'#!/bin/sh\ncase "$*" in *--porcelain=v2*) exec sleep 60;; esac\n'
        f'exec "{real}" "$@"\n'
    )
    (stubs / "git").chmod(0o755)
    return {**env_for(world), "PATH": f"{stubs}{os.pathsep}{PATH}"}


class Terminal:
    """`gw list` with stdin and stderr on one terminal."""

    def __init__(self, world, env: dict[str, str], *flags: str) -> None:
        self.parent, self.child = pty.openpty()
        size = struct.pack("HHHH", 24, 200, 0, 0)
        fcntl.ioctl(self.child, termios.TIOCSWINSZ, size)
        self.seen = ""
        self.proc = subprocess.Popen(
            argv("gw", "list", *flags),
            cwd=world.repo,
            stdin=self.child,
            stdout=subprocess.PIPE,
            stderr=self.child,
            env={**env, "TERM": "xterm-256color"},
            start_new_session=True,
        )

    def until(self, text: str) -> None:
        deadline = time.monotonic() + 15
        while text not in self.seen:
            left = deadline - time.monotonic()
            assert left > 0 and select.select([self.parent], [], [], left)[0], self.seen
            self.seen += os.read(self.parent, 65536).decode(errors="replace")

    def finish(self) -> bytes:
        """What it printed on stdout, within 20 seconds: a third of what the
        `git status` in `slow_git` takes. The terminal is read meanwhile,
        since macOS holds an exit until its output has been."""
        deadline = time.monotonic() + 20
        while self.proc.poll() is None:
            assert time.monotonic() < deadline, self.seen
            if select.select([self.parent], [], [], 0.05)[0]:
                self.seen += os.read(self.parent, 65536).decode(errors="replace")
        return self.proc.communicate()[0]

    def __enter__(self) -> Terminal:
        return self

    def __exit__(self, *_: object) -> None:
        # The group, since a `git status` outlives the command it was for.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.proc.pid, signal.SIGKILL)
        self.proc.wait()
        if self.proc.stdout:
            self.proc.stdout.close()
        os.close(self.child)
        os.close(self.parent)


def test_the_picker_fills_each_status_in_while_it_is_open(world) -> None:
    (world.worktree("one") / "new").write_text("x")
    with Terminal(world, env_for(world)) as term:
        term.until("1 untracked")
        os.write(term.parent, b"one\r")
        out = term.finish()
    assert out.decode().endswith("/one/repo\n")


def test_the_picker_answers_before_any_status_does(world) -> None:
    world.worktree("one")
    with Terminal(world, slow_git(world)) as term:
        term.until("which?")
        assert "…" in term.seen
        os.write(term.parent, b"one\r")
        out = term.finish()
        assert term.proc.returncode == 0
    assert out.decode().endswith("/one/repo\n")


@pytest.mark.parametrize(
    ("flags", "prompt"),
    [((), "which?"), (("--table",), "reading its status"), (("--json",), "reading")],
)
def test_ctrl_c_does_not_wait_for_a_status(world, flags, prompt) -> None:
    world.worktree("one")
    with Terminal(world, slow_git(world), *flags) as term:
        term.until(prompt)
        term.proc.send_signal(signal.SIGINT)
        out = term.finish()
        assert term.proc.returncode == 130, term.seen
    assert out == b""
