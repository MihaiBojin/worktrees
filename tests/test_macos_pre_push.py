"""`scripts/macos-pre-push.bash` runs the macOS job's tests before a push and
marks the pushed commit macos-local only when the checkout is that commit."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "macos-pre-push.bash"
URL = "git@github.com:owner/repo.git"


def run(world, tmp_path: Path, system: str = "Darwin", tests: int = 0, **env: str):
    stubs = tmp_path / "stubs"
    stubs.mkdir(exist_ok=True)
    log = tmp_path / "calls"
    for name, body in {
        "uname": f'[ "$1" = -m ] && echo arm64 || echo {system}',
        "sw_vers": "echo 26.6",
        "uv": f'echo "uv $* GIT_DIR=$GIT_DIR." >>"{log}"; exit {tests}',
        "gh": f'echo "gh $*" >>"{log}"',
    }.items():
        (stubs / name).write_text(f"#!/bin/bash\n{body}\n")
        (stubs / name).chmod(0o755)
    head = world.git("rev-parse", "HEAD")
    proc = subprocess.run(
        [str(SCRIPT)],
        env={
            **os.environ,
            "PATH": f"{stubs}:{os.environ['PATH']}",
            "PRE_COMMIT_TO_REF": head,
            "PRE_COMMIT_REMOTE_URL": URL,
            **env,
        },
        capture_output=True,
        text=True,
    )
    return proc, log, head


def calls(log: Path, want: str = "", wait: float = 0) -> list[str]:
    end = time.monotonic() + wait
    while True:
        lines = log.read_text().splitlines() if log.exists() else []
        if want in "\n".join(lines) or time.monotonic() >= end:
            return lines
        time.sleep(0.05)


def test_hides_the_pushed_repository_from_the_tests(world, tmp_path):
    """git sets GIT_DIR for a hook in a linked worktree, and a test's own
    `git init --bare` would then turn the real repository bare."""
    proc, log, _ = run(world, tmp_path, GIT_DIR=str(world.repo / ".git"))
    assert proc.returncode == 0, proc.stderr
    assert calls(log)[0].endswith("GIT_DIR=.")


def test_marks_the_pushed_commit(world, tmp_path):
    proc, log, head = run(world, tmp_path)
    assert proc.returncode == 0, proc.stderr
    lines = calls(log, "gh ", wait=5)
    assert lines[0].startswith(
        "uv run --all-extras --locked pytest tests/test_assessment.py"
    )
    assert lines[1].startswith(
        f"gh api --method POST repos/owner/repo/statuses/{head} "
    )
    assert "context=macos-local" in lines[1]


@pytest.mark.parametrize("change", ["untracked", "moved"])
def test_leaves_a_different_checkout_unmarked(world, tmp_path, change):
    pushed = world.git("rev-parse", "HEAD")
    if change == "untracked":
        (world.repo / "stray").write_text("x")
    else:
        world.commit("later")
    proc, log, _ = run(world, tmp_path, PRE_COMMIT_TO_REF=pushed)
    assert proc.returncode == 0, proc.stderr
    assert "not the pushed commit" in proc.stderr
    assert [line[:3] for line in calls(log, wait=0.5)] == ["uv "]


def test_a_failing_test_stops_the_push(world, tmp_path):
    proc, log, _ = run(world, tmp_path, tests=1)
    assert proc.returncode == 1
    assert [line[:3] for line in calls(log, wait=0.5)] == ["uv "]


def test_does_nothing_off_macos(world, tmp_path):
    proc, log, _ = run(world, tmp_path, system="Linux")
    assert proc.returncode == 0
    assert calls(log) == []
