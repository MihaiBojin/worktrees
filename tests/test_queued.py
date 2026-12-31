"""Queue discovery, pickup and merge policy through both stand-in forges."""

from __future__ import annotations

import json
import subprocess

import pytest
from conftest import argv
from test_branches import cli
from test_ci import COMMITS, HEAD, JOBS, MERGE, PIPELINE, _check, _mr, _pipeline, _pr
from test_ci_retry import SHA, a_run, failed_job, lost_job, posts, routes
from test_pr_merge import ASYNC, PARENT, PR, REPO, merged, middle, six
from test_stack_link import OPEN, STACKS, stack
from test_sync import origin

GH = "github.com/owner/repo"
GL = "gitlab.com/group/sub/repo"
LAB = "projects/group%2Fsub%2Frepo"
MR = LAB + "/merge_requests/7"
USER = {"id": 41}
QUEUED = "worktrees:queued"
VETO = "worktrees:donotmerge"
EXCLUDED = "worktrees:donotqueue"
HOLD = "worktrees:askahuman"
SHIP = "worktrees:shipit"


def run(world, network, *args, status=0, **env) -> list[dict]:
    proc = subprocess.run(
        argv("gw", "q", *args, "--json"),
        env=network.env(XDG_STATE_HOME=str(world.root / "state"), **env),
        cwd=world.repo,
        text=True,
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == status, (proc.stderr, proc.stdout)
    return json.loads(proc.stdout)["results"] if proc.stdout else []


def writes(network) -> list[list[str]]:
    return [c for c in network.network_calls() if "POST" in c or "PUT" in c]


def review(n=7, names=(QUEUED,), base="main", created="2026-12-01T00:00:00Z") -> dict:
    return {
        "number": n,
        "state": "open",
        "draft": False,
        "title": f"Review {n}",
        "body": "",
        "created_at": created,
        "html_url": f"https://{GH}/pull/{n}",
        "base": {
            "ref": base,
            "repo": {"id": 11, "full_name": "owner/repo", "default_branch": "main"},
        },
        "head": {
            "ref": f"branch{n}",
            "sha": HEAD,
            "repo": {"id": 11, "full_name": "owner/repo"},
        },
        "labels": [{"name": name} for name in names],
    }


def github(*reviews: dict) -> dict:
    api: dict = {
        "user": USER,
        REPO: {"id": 11, "full_name": "owner/repo", "default_branch": "main"},
        "graphql": {"isInMergeQueue": False},
        OPEN: list(reviews),
    }
    views = {}
    for row in reviews:
        n = row["number"]
        views[str(n)] = _pr(
            number=n,
            headRefName=row["head"]["ref"],
            baseRefName=row["base"]["ref"],
            headRepositoryOwner={"login": "owner"},
            isCrossRepository=False,
        )
        path = f"{REPO}/issues/{n}"
        api[f"{REPO}/pulls/{n}"] = row
        api[f"{REPO}/pulls/{n}/merge-async"] = merged()
        api[path + "/events?per_page=100"] = [
            {"id": 2, "actor": USER, "event": "labeled", "label": {"name": QUEUED}}
        ]
        api[path + "/comments?per_page=100"] = []
        api[path + "/comments"] = {}
    return {"$api": api, "$views": views}


def gitlab(names=(QUEUED,)) -> dict:
    mr = _mr(
        title="Review",
        project_id=11,
        labels=list(names),
        draft=False,
        created_at="2026-12-01T00:00:00Z",
        web_url=f"https://{GL}/-/merge_requests/7",
        source_project_id=11,
    )
    return {
        "$view": mr,
        "$api": {
            "user": USER,
            LAB: {
                "id": 11,
                "path_with_namespace": "group/sub/repo",
                "default_branch": "main",
            },
            LAB + "/merge_requests?state=opened&scope=all&per_page=100": [mr],
            MR: mr,
            MR + "/resource_label_events?per_page=100": [
                {"id": 3, "label": {"name": QUEUED}, "action": "add", "user": USER}
            ],
            MR + "/notes?per_page=100": [],
            MR + "/notes": {},
            PIPELINE: _pipeline(),
            JOBS: [],
            COMMITS: [{"id": HEAD, "message": "Feature"}],
            MR + "/merge": {**mr, "state": "merged", "squash_commit_sha": MERGE},
        },
    }


@pytest.mark.parametrize(
    "args",
    [
        ("label", "--queued"),
        ("label", "--all", "7", "--queued"),
        ("label", "7"),
        ("label", "7", "--queued", "--donotqueue"),
        ("merge", "--watch", "0"),
        ("run", "--every", "0m"),
        ("run", "--every", "-5s"),
        ("run", "--every", "300"),
        ("run", "--every", "1d"),
        ("run", "--every", "1.5h"),
        ("run", "--every", "5m", "--watch", "300"),
        ("run", "--every", "99999999999999h"),
        ("repos", "allow"),
        ("repos", "list", GH),
        ("auto", "mine"),
    ],
)
def test_invalid_scope(world, network, args):
    run(world, network, *args, status=2)
    assert not network.network_calls()


def test_no_ambient_authority(world, network):
    origin(world)
    network.answer(github(review()))
    assert not run(world, network, "merge")
    run(world, network, "merge", "--repo", GH, status=3)
    assert not network.network_calls()
    run(world, network, "repos", "allow", GH)
    assert run(world, network, "repos", "list") == [
        {"repository": GH, "status": "allowed"}
    ]
    run(world, network, "merge", status=3, WORKTREES_OFFLINE="1")
    assert not run(world, network, "repos", "disallow", GH)
    assert not run(world, network, "merge")
    assert not writes(network)


@pytest.mark.parametrize("forge", [GH, GL])
def test_queue_works_without_a_checkout_on_the_worker(world, network, forge):
    network.answer(github(review()) if forge == GH else gitlab())
    run(world, network, "repos", "allow", forge)
    assert run(world, network, "scope")[0]["status"] == "queued"
    assert not writes(network)
    [row] = run(world, network, "merge")
    assert row["status"] == "merged", row
    assert row["sha"] == MERGE
    pickup, merge = writes(network)
    assert any("picked up" in arg and HEAD in arg for arg in pickup)
    assert merge[2] == (ASYNC if forge == GH else MR + "/merge")
    assert "sha=" + HEAD in merge
    assert not any(c[0] == "git" for c in network.network_calls())


def test_no_duplicate_receipt_and_only_trusted_labels(world, network):
    data = github(
        review(),
        review(8),
        review(9, (SHIP,)),
        review(10, (QUEUED, EXCLUDED)),
        review(11, (QUEUED, HOLD)),
    )
    api = data["$api"]
    api[REPO + "/issues/7/comments?per_page=100"] = {
        "$pages": [[], [{"user": USER, "body": f"<!-- worktrees:pickup {HEAD} -->"}]]
    }
    api[REPO + "/issues/8/events?per_page=100"][0]["actor"] = {"id": 9}
    network.answer(data)
    run(world, network, "repos", "allow", GH)
    assert [r["status"] for r in run(world, network, "merge")] == [
        "merged",
        "blocked",
        "blocked",
    ]
    assert [c[2] for c in writes(network)] == [ASYNC]


def test_account_or_project_change_revokes_access(world, network):
    data = github(review())
    network.answer(data)
    run(world, network, "repos", "allow", GH)
    run(world, network, "repos", "allow", GH.replace("owner", "Owner"), status=3)
    for endpoint in ("user", REPO):
        data["$api"][endpoint]["id"] += 1
        network.answer(data)
        assert run(world, network, "merge", status=3)[0]["status"] == "error"
        data["$api"][endpoint]["id"] -= 1
    assert not writes(network)


@pytest.mark.parametrize("batch", ["-a", "--all"])
def test_handoff_labels_only_and_verifies_readback(world, network, batch):
    origin(world)
    data = github(review(names=()))
    api = data["$api"]
    api[REPO + "/labels?per_page=100"] = [{"name": SHIP}]
    api[REPO + "/labels"] = {}
    api[REPO + "/issues/7/labels"] = []
    api[PR] = {"$sequence": [review(names=()), review(names=(QUEUED, SHIP))]}
    network.answer(data)
    [row] = run(world, network, "label", "--queued", batch, "--shipit")
    assert row["status"] == "queued"
    create, post = writes(network)
    assert "name=" + QUEUED in create
    assert "labels[]=" + SHIP in post and "labels[]=" + QUEUED in post
    assert not any(c[1:3] == ["pr", "view"] for c in network.network_calls())


@pytest.mark.parametrize("status", ["skipped", "failed", "running", "manual"])
def test_gitlab_requires_a_successful_pipeline(world, network, status):
    data = gitlab()
    data["$api"][PIPELINE] = _pipeline(status=status)
    data["$view"]["head_pipeline"]["status"] = status
    network.answer(data)
    run(world, network, "repos", "allow", GL)
    [result] = run(world, network, "merge", status=1 if status == "failed" else 0)
    assert result["status"] == {"failed": "repair", "running": "waiting"}.get(
        status, "blocked"
    )
    assert [c[2] for c in writes(network)] == [MR + "/notes"]


def test_gitlab_label_adds_without_replacing(world, network):
    world.git("remote", "add", "origin", f"https://{GL}.git")
    data = gitlab()
    mr = data["$api"][MR]
    data["$api"][MR] = {"$sequence": [mr, {}, dict(mr, labels=[QUEUED, EXCLUDED])]}
    network.answer(data)
    run(world, network, "label", "7", "--donotqueue")
    [call] = writes(network)
    assert "add_labels=" + EXCLUDED in call


@pytest.mark.parametrize("forge", [GH, GL])
def test_direct_merge_rechecks_labels_and_comments(world, network, forge):
    world.git("remote", "add", "origin", f"https://{forge}.git")
    data = github(review()) if forge == GH else gitlab()
    api = data["$api"]
    if forge == GH:
        api[PR] = {"$sequence": [review(), review(), review(), review(names=(VETO,))]}
    else:
        api[MR]["labels"] = [VETO]
    network.answer(data)
    proc = cli(
        world, "merge", "7", "--match-head-commit", HEAD, "--json", env=network.env()
    )
    assert proc.returncode == 3 and VETO in proc.stderr, proc.stderr
    [call] = writes(network)
    assert "POST" in call and any(VETO in arg for arg in call)


def test_parent_veto_stops_entire_native_merge(world, network):
    origin(world)
    middle(
        network,
        routes={
            PARENT: {**six(), "labels": [{"name": VETO}]},
            "user": USER,
            REPO + "/issues/6/comments?per_page=100": [],
            REPO + "/issues/6/comments": {},
        },
    )
    proc = cli(world, "merge", "7", "--json", env=network.env())
    assert proc.returncode == 3 and VETO in proc.stderr
    assert [c[2] for c in writes(network)] == [REPO + "/issues/6/comments"]


def test_recheck_exclusion_after_pickup(world, network):
    data = github(review())
    data["$api"][PR] = {
        "$sequence": [
            review(),
            review(),
            review(),
            review(),
            review(names=(QUEUED, EXCLUDED)),
        ]
    }
    network.answer(data)
    run(world, network, "repos", "allow", GH)
    [row] = run(world, network, "merge")
    assert EXCLUDED in row["reason"]
    assert all(c[2] != ASYNC for c in writes(network))


def test_oldest_first_stack_parents_and_independent_failures(world, network):
    data = github(
        review(9, created="2026-11-01T00:00:00Z"),
        review(),
        review(4, base="branch7"),
        review(10),
    )
    data["$views"]["10"]["mergeStateStatus"] = "DIRTY"
    data["$api"][STACKS] = {"$http": 201, "$body": stack(7, 4)}
    network.answer(data)
    run(world, network, "repos", "allow", GH)
    rows = run(world, network, "merge", status=1)
    assert [r["status"] for r in rows] == ["merged", "waiting", "merged", "conflict"]
    assert [c[2] for c in writes(network) if "PUT" in c] == [
        REPO + "/pulls/9/merge-async",
        ASYNC,
    ]


def _page(nodes: list, cursor: str | None = None) -> dict:
    return {
        "data": {
            "viewer": {
                "login": "me",
                "pullRequests": {
                    "nodes": nodes,
                    "pageInfo": {"hasNextPage": bool(cursor), "endCursor": cursor},
                },
            }
        }
    }


MINE = {
    "author": {"login": "me"},
    "number": 7,
    "url": "https://github.com/external/repo/pull/7",
}


def test_mine_preserves_visible_pages_when_one_org_refuses(world, network):
    partial = {**_page([None], "next"), "errors": [{"type": "FORBIDDEN"}]}
    pages = [{"$fail": partial}, _page([MINE])]
    network.answer({"$api": {"graphql": {"$sequence": pages}}})
    row, error = run(
        world, network, "scope", "--mine", "--host", "github.com", status=3
    )
    assert row["url"] == MINE["url"] and not row["allowed"]
    assert "partial" in error["reason"]
    assert any("endCursor=next" in c for c in network.network_calls())
    assert not writes(network)


def test_scope_mine_only_discovers(world, network):
    network.answer(
        {
            "$api": {
                "graphql": _page([MINE]),
                "merge_requests?scope=created_by_me&state=opened&per_page=100": [_mr()],
            }
        }
    )
    rows = run(
        world,
        network,
        "scope",
        "--mine",
        "--host",
        "github.com",
        "--host",
        "gitlab.com",
    )
    assert {r["repository"] for r in rows} == {
        "github.com/external/repo",
        "gitlab.com/owner/repo",
    }
    assert not any(r["allowed"] for r in rows)
    assert not writes(network)


@pytest.mark.parametrize("lost", [True, False])
def test_queued_retry_or_repair(world, network, lost):
    row = review()
    row["head"]["sha"] = SHA
    data = github(row)
    data["$api"] = {
        **routes(a_run(), jobs=[lost_job() if lost else failed_job()])["$api"],
        **data["$api"],
    }
    data["$views"]["7"].update(
        headRefOid=SHA,
        statusCheckRollup=[_check(conclusion="CANCELLED" if lost else "FAILURE")],
    )
    network.answer(data)
    run(world, network, "repos", "allow", GH)
    [result] = run(world, network, "merge", status=0 if lost else 1)
    assert result["status"] == ("waiting" if lost else "repair"), result
    assert len(posts(network)) == (2 if lost else 1)
    if lost:
        assert result["reran"] == [12]
    else:
        assert result["checks"][0]["state"] == "FAILURE"


@pytest.mark.parametrize(
    "command,flag,value,seconds",
    [
        ("run", "--every", "30s", 30),
        ("run", "--every", "5m", 300),
        ("run", "--every", "1h", 3600),
        ("merge", "--watch", "300", 300),
    ],
)
def test_watch_rediscovers_within_one_allowed_repo(
    world, network, command, flag, value, seconds
):
    network.answer(gitlab())
    run(world, network, "repos", "allow", GL)
    data = github(review(), review(8))
    data["$api"][OPEN] = {"$sequence": [[review(8)], [review(8), review()]]}
    data["$api"][REPO + "/pulls/8/merge-async"] = {"status": "enqueued", "details": {}}
    data["$views"]["7"]["mergeStateStatus"] = "BEHIND"
    network.answer(data)
    run(world, network, "repos", "allow", GH)
    cmd = argv("gw", "q", command, flag, value, "--repo", GH, "--json")
    cmd[2] = (
        "from worktrees import queued; import sys; "
        "from types import SimpleNamespace; "
        "queued.time = SimpleNamespace(sleep=lambda n: print(n, file=sys.stderr)); "
        + cmd[2]
    )
    proc = subprocess.run(
        cmd,
        env=network.env(XDG_STATE_HOME=str(world.root / "state")),
        cwd=world.repo,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 1, (proc.stderr, proc.stdout)
    assert proc.stderr.strip() == str(seconds)
    assert [
        [r["status"] for r in json.loads(line)["results"]]
        for line in proc.stdout.splitlines()
    ] == [["enqueued"], ["rebase", "blocked"]]
    assert len(writes(network)) == 3


@pytest.mark.parametrize("tip", [HEAD, "9" * 40])
def test_gitlab_child_waits_for_proof_of_a_finished_base(world, network, tip):
    data = gitlab()
    data["$view"]["target_branch"] = "previous"
    api = data["$api"]
    api[LAB + "/repository/branches/previous"] = {"commit": {"id": tip}}
    api[
        LAB
        + "/merge_requests?state=merged&scope=all&source_branch=previous&per_page=100"
    ] = [_mr(iid=6, source_branch="previous", source_project_id=11, state="merged")]
    network.answer(data)
    run(world, network, "repos", "allow", GL)
    [result] = run(world, network, "merge", status=1 if tip == HEAD else 0)
    assert result["status"] == ("rebase" if tip == HEAD else "blocked")
    assert [c[2] for c in writes(network)] == [MR + "/notes"]


@pytest.mark.parametrize("forge", [GH, GL])
def test_veto_scope_is_read_only_and_merge_deduplicates(world, network, forge):
    data = (
        github(review(names=(QUEUED, VETO))) if forge == GH else gitlab((QUEUED, VETO))
    )
    path = REPO + "/issues/7/comments" if forge == GH else MR + "/notes"
    data["$api"][path + "?per_page=100"] = [
        {
            "user" if forge == GH else "author": USER,
            "body": f"<!-- worktrees:veto {HEAD} -->",
        }
    ]
    network.answer(data)
    run(world, network, "repos", "allow", forge)
    assert run(world, network, "scope")[0]["status"] == "blocked"
    assert VETO in run(world, network, "merge")[0]["reason"]
    assert not writes(network)
