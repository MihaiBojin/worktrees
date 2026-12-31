"""Process open reviews independently, bottom first within a stack."""

from __future__ import annotations

import time
from collections.abc import Iterator

from . import audit, branch_forge, ci, ci_retry, forge, pr_merge, stack_link
from . import repo as R
from .errors import Refused
from .git import options
from .queue_policy import Held, Project


def repository() -> str:
    selected = branch_forge.provider(R.remote())
    if not selected or selected[0] != "gh":
        raise Refused("gw merge-ready supports GitHub pull requests")
    return selected[1]


def _queued(repo: str, number: int) -> bool:
    # gh pr view does not expose queue membership.
    host, owner, name = repo.split("/", 2)
    pull = forge.document(
        [
            "gh",
            "api",
            "graphql",
            "--hostname",
            host,
            "-f",
            "query=query($owner:String!,$name:String!,$n:Int!) {"
            " repository(owner:$owner,name:$name) {"
            " pullRequest(number:$n) { isInMergeQueue } } }",
            "-f",
            f"owner={owner}",
            "-f",
            f"name={name}",
            "-F",
            f"n={number}",
            "--jq",
            ".data.repository.pullRequest",
        ]
    )
    queued = pull.get("isInMergeQueue") if pull else None
    if not isinstance(queued, bool):
        raise Refused("could not verify merge queue membership")
    return queued


def _failed(snapshot: dict, queued: bool = False) -> dict:
    pr = snapshot["pr"]

    def check() -> None:
        Project(pr["repository"]).check(
            pr["number"], pr["headSha"], pr["baseRef"], queued=True
        )

    retry = ci_retry.step(
        pr["number"],
        "",
        "",
        expected=(pr["repository"], pr["headSha"]),
        before_rerun=check if queued else None,
    )
    state = retry["state"]
    if state in ("closed", "merged"):
        return {"status": state}
    if state in ("waiting", "running"):
        return {"status": "waiting", "next": retry["next"], "reran": retry["reran"]}
    failed = [check for check in snapshot["checks"] if check["state"] == "FAILURE"]
    if state == "gave-up" or not failed:
        return {"status": "blocked", "reason": f"CI retry ended with {state}"}
    return {"status": "repair", "checks": failed, "jobs": retry["jobs"]}


def _process(snapshot: dict, default: str, *, queued: bool = False) -> dict:
    pr = snapshot["pr"]
    gitlab = pr["repository"].startswith("gitlab.")
    if queued and not snapshot["stale"]:
        if pr["mergeable"] == "CONFLICTING" or pr["mergeStateStatus"] in (
            "DIRTY",
            "CONFLICT",
        ):
            return {"status": "conflict"}
        if pr["mergeStateStatus"] in ("BEHIND", "NEED_REBASE"):
            return {"status": "rebase"}
    if snapshot["stale"] or snapshot["checksState"] == "pending":
        return {"status": "waiting", "reason": "CI is pending"}
    if snapshot["checksState"] == "failed":
        if gitlab:
            failed = [c for c in snapshot["checks"] if c["bucket"] == "fail"]
            if not failed:
                raise Refused("pipeline cancelled")
            return {"status": "repair", "checks": failed, "jobs": []}
        return _failed(snapshot, queued)
    if gitlab:
        if (
            pr["mergeable"] != "MERGEABLE"
            or snapshot["checksState"] != "passed"
            or (snapshot["pipeline"] or {}).get("status") != "success"
        ):
            raise Refused(
                f"GitLab merge state is {pr['mergeStateStatus']}, "
                f"CI is {snapshot['checksState']}"
            )
    elif pr["mergeStateStatus"] == "UNKNOWN" or pr["mergeable"] == "UNKNOWN":
        return {"status": "waiting", "reason": "GitHub is checking mergeability"}
    else:
        pr_merge.require_green(snapshot)
        pr_merge._ready(snapshot, pr["headSha"])
    try:
        outcome = pr_merge.merge(
            pr["number"],
            pr["headSha"],
            None,
            None,
            ready_on=(pr["repository"], default),
            queued=queued,
        )
    except Held:
        raise
    except Refused as exc:
        # A lost response can mean the merge is already in progress.
        return {"status": "refused", "reason": str(exc)}
    audit.record("merge.outcome", number=pr["number"], head=pr["headSha"], **outcome)
    return outcome


def sweep(
    repo: str,
    numbers: list[int],
    scope: set[int],
    grace: bool,
    submitted: dict[int, str],
) -> list[dict]:
    """Link children before submitting any parent that GitHub may rewrite."""
    _, project = pr_merge._request(repo, "", version=None)
    default = project.get("default_branch")
    if not isinstance(default, str) or not default:
        raise Refused(f"could not read the default branch of {repo}")
    results = {}
    ready = {}
    for number in numbers:
        row: dict = {"number": number}
        results[number] = row
        try:
            snapshot = pr_merge._snapshot(number)
            pr = snapshot["pr"]
            row.update(
                url=pr["url"],
                headSha=pr["headSha"],
                headRef=pr["headRef"],
                baseRef=pr["baseRef"],
                source=pr["source"],
            )
            if pr["repository"] != repo:
                raise Refused("the default repository changed")
            if pr["state"] in ("CLOSED", "MERGED"):
                row["status"] = pr["state"].lower()
            elif pr["state"] != "OPEN":
                raise Refused("unrecognized pull request state")
            elif pr["draft"]:
                row["status"] = "draft"
            elif _queued(repo, number):
                row["status"] = "enqueued"
            elif submitted.get(number) == pr["headSha"]:
                raise Refused("this head was already submitted for merge")
            elif pr["autoMerge"]:
                raise Refused("GitHub auto-merge is already enabled")
            elif pr["reviewDecision"] == "CHANGES_REQUESTED":
                raise Refused("reviewers requested changes")
            elif pr["baseRef"] != default:
                stack = stack_link.link([number], repository=repo)
                members = stack["pull_requests"]
                below = members[: members.index(number)]
                if not below or below[-1] not in scope:
                    raise Refused(f"base {pr['baseRef']} is outside this merge")
                row.update(status="waiting", parent=below[-1], stack=stack["stack"])
            elif grace and not snapshot["checks"]:
                row.update(status="waiting", reason="waiting for CI to start")
            else:
                ready[number] = snapshot
        except Refused as exc:
            row.update(status="blocked", reason=str(exc))

    for number, snapshot in ready.items():
        try:
            results[number].update(_process(snapshot, default))
        except Refused as exc:
            results[number].update(status="blocked", reason=str(exc))
    return list(results.values())


def passes(numbers: list[int], wait: bool, watch: int | None) -> Iterator[dict]:
    """Wait on a fixed set, or rediscover open numbers on every watch pass."""
    repo = repository()
    start = time.monotonic()
    scope = set(numbers)
    results: dict[int, dict] = {}
    submitted: dict[int, str] = {}
    while True:
        if not numbers or watch:
            numbers = sorted({row["number"] for row in stack_link.open_pulls(repo)})
            scope = set(numbers)
            submitted = {n: head for n, head in submitted.items() if n in scope}
        rows = sweep(
            repo,
            numbers,
            scope,
            wait and time.monotonic() - start < ci.GRACE,
            submitted,
        )
        results.update((r["number"], r) for r in rows)
        for row in rows:
            parent = results.get(row.get("parent", 0))
            if parent and parent["status"] in ("draft", "blocked", "closed"):
                row.update(
                    status="blocked",
                    reason=f"parent #{parent['number']} is {parent['status']}",
                )
        report = {"repository": repo, "results": list(results.values())}
        statuses = {r["status"] for r in rows}
        if statuses.intersection({"repair", "refused", "pending", "failed"}):
            yield report
            return
        if watch:
            yield report
            submitted.update(
                (r["number"], r["headSha"])
                for r in rows
                if r["status"] in ("merged", "enqueued")
            )
            results.clear()
            options.log.clear()
            time.sleep(watch)
        else:
            numbers = [
                r["number"] for r in rows if r["status"] in ("waiting", "head-moved")
            ]
            if (
                not wait
                or not numbers
                or time.monotonic() + ci.INTERVAL > start + ci.WAIT
            ):
                yield report
                return
            time.sleep(ci.INTERVAL)
        if repository() != repo:
            raise Refused("the default repository changed")
