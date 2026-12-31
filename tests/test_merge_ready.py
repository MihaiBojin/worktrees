"""Exercise the merge worker through the CLI against the stand-in forge."""

from __future__ import annotations

import json
import subprocess

import pytest
from conftest import argv
from test_ci import HEAD, MERGE, _check, _pr
from test_ci_retry import SHA, a_run, failed_job, lost_job, posts, routes
from test_pr_merge import (
    ASYNC,
    PARENT,
    PR,
    STACK,
    member,
    merged,
    pull,
    stack_info,
    writes,
)
from test_pr_merge import stack as native_stack
from test_stack_link import OPEN, STACKS, stack
from test_sync import origin


@pytest.fixture
def github(world, network):
    origin(world)
    return network


def run(world, github, *args, setup="", **env) -> subprocess.CompletedProcess[str]:
    data = json.loads(github.responses.read_text())
    data.setdefault("$api", {})["repos/owner/repo"] = {"default_branch": "main"}
    data["$api"].setdefault("graphql", {"isInMergeQueue": False})
    github.answer(data)
    command = argv("gw", "merge-ready", *args, "--json")
    command[2] = "from worktrees import ci; ci.INTERVAL = 0; " + setup + command[2]
    return subprocess.run(
        command,
        cwd=world.repo,
        text=True,
        capture_output=True,
        timeout=30,
        env=github.env(XDG_STATE_HOME=str(world.root / "state"), **env),
    )


def review(number=7, base="main", head_ref="feature", **extra) -> dict:
    return pull(
        number=number,
        head={"ref": head_ref, "sha": HEAD, "repo": {"full_name": "owner/repo"}},
        base={
            "ref": base,
            "repo": {"full_name": "owner/repo", "default_branch": "main"},
        },
        **extra,
    )


def test_one_head_is_checked_and_pinned(world, github):
    github.answer({"$view": _pr(), "$api": {PR: review(), ASYNC: merged()}})
    proc = run(world, github, "7", "--wait", GH_REPO="other/fork")
    assert proc.returncode == 0, proc.stderr
    [row] = json.loads(proc.stdout)["results"]
    assert row["status"] == "merged" and row["sha"] == MERGE
    [call] = writes(github)
    assert call[2] == ASYNC and f"sha={HEAD}" in call
    assert not posts(github)


def test_all_continues_past_unreadable_draft_and_pending_reviews(world, github):
    github.answer(
        {
            "$views": {
                "7": _pr(),
                "8": _pr(number=8, isDraft=True),
                "9": _pr(number=9, statusCheckRollup=[_check(status="IN_PROGRESS")]),
            },
            "$api": {
                OPEN: {"$pages": [[review(8), review(9)], [review(10), review()]]},
                PR: review(),
                ASYNC: merged(),
            },
        }
    )
    proc = run(world, github, "--all")
    rows = json.loads(proc.stdout)["results"]
    assert {r["number"]: r["status"] for r in rows} == {
        7: "merged",
        8: "draft",
        9: "waiting",
        10: "blocked",
    }
    assert [c[2] for c in writes(github)] == [ASYNC]
    assert any(OPEN in c and "--paginate" in c for c in github.network_calls())


@pytest.mark.parametrize(
    "change",
    [
        {"reviewDecision": "CHANGES_REQUESTED"},
        {"reviewDecision": "REVIEW_REQUIRED"},
        {"mergeStateStatus": "DIRTY"},
        {"mergeStateStatus": "BLOCKED"},
        {"statusCheckRollup": []},
        {"statusCheckRollup": [_check(conclusion="SKIPPED")]},
        {"statusCheckRollup": [_check(conclusion="NEUTRAL")]},
        {"mergeable": "CONFLICTING"},
        {"autoMergeRequest": {"enabledAt": "yesterday"}},
        {"isDraft": True},
        {"state": "CLOSED"},
    ],
)
def test_ineligible_pr_never_reaches_a_write_or_repair(world, github, change):
    github.answer({"$view": _pr(**change), "$api": {PR: review(), ASYNC: merged()}})
    proc = run(world, github, "7")
    [row] = json.loads(proc.stdout)["results"]
    assert row["status"] in ("blocked", "draft", "closed", "waiting")
    assert not writes(github) and not posts(github)


@pytest.mark.parametrize(
    "change",
    [
        {"headRefOid": "e" * 40},
        {"statusCheckRollup": []},
        {"reviewDecision": "CHANGES_REQUESTED"},
    ],
)
def test_readiness_must_survive_the_merge_recheck(world, github, change):
    github.answer(
        {
            "$view": [_pr(), _pr(), _pr(**change)],
            "$api": {PR: review(), ASYNC: merged()},
        }
    )
    proc = run(world, github, "7")
    assert json.loads(proc.stdout)["results"][0]["status"] != "merged"
    assert not writes(github)


@pytest.mark.parametrize("lost", [False, True])
def test_only_code_failures_reach_repair(world, github, lost):
    data = routes(a_run(), jobs=[lost_job() if lost else failed_job()])
    data["$view"] = _pr(
        headRefOid=SHA,
        headRefName="feature/x",
        statusCheckRollup=[_check(conclusion="CANCELLED" if lost else "FAILURE")],
    )
    github.answer(data)
    proc = run(world, github, "7")
    [row] = json.loads(proc.stdout)["results"]
    assert row["headSha"] == SHA
    assert not writes(github)
    if lost:
        assert row["status"] == "waiting"
        assert row["reran"] == [12]
        assert len(posts(github)) == 1
    else:
        assert row["status"] == "repair"
        assert row["checks"][0]["link"].endswith("/job/tests")
        assert not posts(github)


def test_child_links_but_does_not_merge_an_unnamed_parent(world, github):
    parent = review(6)
    github.answer(
        {
            "$view": _pr(baseRefName="feature", headRefName="child"),
            "$api": {
                PR: review(base="feature", head_ref="child"),
                OPEN: [parent],
                "repos/owner/repo/pulls/6": parent,
                STACKS: {"$http": 201, "$body": stack(6, 7)},
            },
        }
    )
    proc = run(world, github, "7")
    assert json.loads(proc.stdout)["results"][0]["status"] == "blocked"
    assert posts(github) == [STACKS]
    assert not writes(github)


def test_scope_cannot_expand_between_ci_and_merge(world, github):
    github.answer(
        {
            "$view": _pr(),
            "$api": {
                PR: review(
                    base="feature", head_ref="child", stack=stack_info(position=2)
                ),
                STACK: native_stack([member(6), member()]),
                PARENT: review(6),
                ASYNC: merged(),
            },
        }
    )
    proc = run(world, github, "7")
    assert "cannot merge alone" in json.loads(proc.stdout)["results"][0]["reason"]
    assert not writes(github)


@pytest.mark.parametrize("draft", [True, False])
def test_wait_merges_parent_before_rechecking_retargeted_child(world, github, draft):
    child = review(base="feature", head_ref="child")
    parent = review(6, draft=draft)
    github.answer(
        {
            "$views": {
                "6": _pr(number=6, isDraft=draft),
                "7": [
                    _pr(baseRefName="feature", headRefName="child"),
                    _pr(headRefName="child"),
                ],
            },
            "$api": {
                OPEN: [parent, child],
                PR: {"$sequence": [child, review(head_ref="child")]},
                PARENT: parent,
                STACKS: {"$http": 201, "$body": stack(6, 7)},
                PARENT + "/merge-async": merged(),
                ASYNC: merged(),
            },
        }
    )
    proc = run(world, github, "7", "6", "--wait")
    rows = json.loads(proc.stdout)["results"]
    assert [r["status"] for r in rows] == (
        ["blocked", "draft"] if draft else ["merged", "merged"]
    )
    assert [c[2] for c in writes(github)] == (
        [] if draft else [PARENT + "/merge-async", ASYNC]
    )


def test_wait_keeps_initial_numbers_and_gives_new_checks_time_to_start(world, github):
    github.answer(
        {
            "$view": [_pr(statusCheckRollup=[]), _pr()],
            "$api": {
                OPEN: {"$sequence": [[review()], [review(8)]]},
                PR: review(),
                ASYNC: merged(),
            },
        }
    )
    proc = run(world, github, "--all", "--wait")
    [row] = json.loads(proc.stdout)["results"]
    assert (row["number"], row["status"]) == (7, "merged")
    assert sum(OPEN in c for c in github.network_calls()) == 1


def test_wait_returns_waiting_at_deadline(world, github):
    github.answer({"$view": _pr(statusCheckRollup=[_check(status="QUEUED")])})
    proc = run(world, github, "7", "--wait", setup="ci.WAIT = 0; ")
    assert json.loads(proc.stdout)["results"][0]["status"] == "waiting"
    assert not writes(github)


def test_watch_discovers_new_reviews_and_stops_for_repair(world, github):
    data = routes(a_run(), jobs=[failed_job()])
    data["$api"].update(
        {
            OPEN: {"$sequence": [[], [review(8)], [review(8), review()]]},
            "repos/owner/repo/pulls/8": review(8),
            "repos/owner/repo/pulls/8/merge-async": {
                "status": "enqueued",
                "details": {},
            },
        }
    )
    data["$views"] = {
        "8": _pr(number=8),
        "7": _pr(headRefOid=SHA, statusCheckRollup=[_check(conclusion="FAILURE")]),
    }
    github.answer(data)
    proc = run(world, github, "--all", "--watch", "1")
    assert proc.returncode == 1, proc.stderr
    assert [
        [r["status"] for r in json.loads(line)["results"]]
        for line in proc.stdout.splitlines()
    ] == [[], ["enqueued"], ["repair", "blocked"]]
    assert len(writes(github)) == 1


@pytest.mark.parametrize(
    "queue, status", [({"isInMergeQueue": True}, "enqueued"), ({}, "blocked")]
)
def test_fresh_worker_checks_for_outstanding_merges(world, github, queue, status):
    github.answer(
        {"$view": _pr(), "$api": {"graphql": queue, PR: review(), ASYNC: merged()}}
    )
    proc = run(world, github, "7")
    assert json.loads(proc.stdout)["results"][0]["status"] == status
    assert not writes(github)


def test_new_head_stops_retry_and_repair(world, github):
    data = routes(a_run(), jobs=[lost_job()])
    data["$view"] = _pr(statusCheckRollup=[_check(conclusion="FAILURE")])
    github.answer(data)
    proc = run(world, github, "7")
    assert json.loads(proc.stdout)["results"][0]["status"] == "blocked"
    assert not posts(github)


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--all", "7"],
        ["7", "--watch", "60"],
        ["--all", "--watch", "0"],
        ["--all", "--wait", "--watch", "60"],
    ],
)
def test_scope_and_repeat_are_explicit(world, github, args):
    assert run(world, github, *args).returncode == 2
    assert not github.network_calls()


def test_offline_never_reads_or_writes_github(world, github):
    assert run(world, github, "--all", WORKTREES_OFFLINE="1").returncode == 3
    assert not github.network_calls()
