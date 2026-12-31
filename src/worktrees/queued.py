"""One worker for the repositories this account has explicitly allowed."""

from __future__ import annotations

import fcntl
import re
import time
from collections.abc import Iterator
from urllib.parse import quote

from . import branch_forge, ci_retry, forge, merge_ready, pr_merge, stack_link
from . import repo as R
from .errors import Refused
from .git import options
from .queue_policy import Project, allowed, labels


def current() -> str:
    selected = branch_forge.provider(R.remote())
    if not selected:
        raise Refused("use a GitHub or GitLab checkout or name a repository")
    return selected[1]


def _github_mine(host: str) -> Iterator[dict]:
    # gh exits nonzero even when only some organizations deny access.
    args = [
        "gh",
        "api",
        "graphql",
        "--hostname",
        host,
        "-f",
        "query=query($endCursor:String){viewer{login "
        "pullRequests(first:100,states:[OPEN],after:$endCursor){"
        "pageInfo{hasNextPage endCursor} nodes{number url author{login}}}}}",
    ]
    page_args: list[str] = []
    cursors: set[str] = set()
    partial = False
    while True:
        proc = forge._run(args + page_args)
        response = forge._json(proc.stdout) if proc else None
        try:
            if not isinstance(response, dict) or not proc:
                raise ValueError
            viewer = response["data"]["viewer"]
            pulls = viewer["pullRequests"]
            page = pulls["pageInfo"]
            partial |= bool(proc.returncode or response.get("errors"))
            for node in pulls["nodes"]:
                if not node:
                    partial = True
                elif node["author"]["login"] == viewer["login"]:
                    yield node
            if page["hasNextPage"] is False:
                break
            cursor = page["endCursor"]
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise ValueError
            cursors.add(cursor)
            page_args = ["-f", f"endCursor={cursor}"]
        except (KeyError, TypeError, ValueError):
            raise Refused(f"could not discover reviews on {host}") from None
    if partial:
        raise Refused(f"{host} returned partial results. Some reviews are unavailable")


def mine(host: str) -> Iterator[dict]:
    """Account-wide discovery is read-only and never feeds the worker."""
    if not re.fullmatch(r"(github|gitlab)\.[a-zA-Z0-9.-]+", host):
        raise Refused(f"unrecognized host {host}")
    github = host.startswith("github.")
    if github:
        rows = _github_mine(host)
    else:
        listed = forge.pages(
            [
                "glab",
                "api",
                "merge_requests?scope=created_by_me&state=opened&per_page=100",
                "--hostname",
                host,
                "--paginate",
            ]
        )
        if listed is None:
            raise Refused(f"could not discover reviews on {host}")
        rows = iter(listed)
    for row in rows:
        number = row.get("number" if github else "iid")
        url = row.get("url" if github else "web_url")
        suffix = ("/pull/" if github else "/-/merge_requests/") + str(number)
        if (
            type(number) is not int
            or number < 1
            or not isinstance(url, str)
            or not url.startswith(f"https://{host}/")
            or not url.endswith(suffix)
        ):
            raise Refused(f"invalid review on {host}")
        name = url.removeprefix("https://").removesuffix(suffix)
        yield {"repository": name, "number": number, "url": url}


def discover(hosts: list[str]) -> list[dict]:
    entries = allowed()
    if not hosts:
        hosts = sorted({name.split("/")[0] for name in entries})
        for tool, host in (("gh", "github.com"), ("glab", "gitlab.com")):
            if host not in hosts and forge.authenticated(tool, host):
                hosts.append(host)
    rows = []
    for host in dict.fromkeys(hosts):
        try:
            for row in mine(host):
                rows.append(
                    {
                        **row,
                        "allowed": row["repository"] in entries,
                        "status": "discovered",
                    }
                )
        except Refused as exc:
            rows.append({"repository": host, "status": "error", "reason": str(exc)})
    return rows


def mark(project: Project, numbers: list[int], names: list[str]) -> list[dict]:
    if not numbers:
        numbers = [
            r.get("number" if project.github else "iid", 0) for r in project.opened()
        ]
        if any(type(n) is not int or n < 1 for n in numbers):
            raise Refused("invalid review number")
    rows = []
    for number in dict.fromkeys(numbers):
        try:
            result = project.mark(number, names)
        except Refused as exc:
            result = {"number": number, "status": "error", "reason": str(exc)}
        rows.append({"repository": project.name, **result})
    return rows


def _reviews(project: Project) -> list[dict]:
    identity = project.authorize()
    info = project.read(project.root)
    default = info.get("default_branch")
    if not isinstance(default, str) or not default or info.get("id") != identity[0]:
        raise Refused("could not read the default branch")
    result = []
    for item in project.opened():
        if project.github:
            number, url = item.get("number"), item.get("html_url")
            head = (item.get("head") or {}).get("ref")
            sha = (item.get("head") or {}).get("sha")
            base = (item.get("base") or {}).get("ref")
            local = ((item.get("head") or {}).get("repo") or {}).get("id") == info["id"]
        else:
            number, url = item.get("iid"), item.get("web_url")
            head, base = item.get("source_branch"), item.get("target_branch")
            sha = item.get("sha")
            local = item.get("source_project_id") == info["id"]
        created = item.get("created_at")
        if (
            type(number) is not int
            or number < 1
            or not all(isinstance(s, str) and s for s in (head, base, url, created))
        ):
            raise Refused("unreadable open review")
        names = labels(item)
        status = "queued" if "queued" in names else "unqueued"
        if "donotqueue" in names:
            status = "excluded"
        result.append(
            {
                "repository": project.name,
                "number": number,
                "url": url,
                "created": created,
                "headRef": head,
                "baseRef": base,
                "default": default,
                "local": local,
                "status": status,
                "labels": sorted(names),
                "headSha": sha,
            }
        )
    return result


def _accept(row: dict) -> dict:
    project = Project(row["repository"])
    number = row["number"]
    snapshot = pr_merge._snapshot(number, project.name)
    pr = snapshot["pr"]
    sha = pr["headSha"]
    if (
        pr["state"] != "OPEN"
        or sha != row["headSha"]
        or pr["headRef"] != row["headRef"]
        or pr["baseRef"] != row["baseRef"]
    ):
        raise Refused("review changed during discovery")
    if pr["draft"]:
        raise Refused("draft")
    row["source"] = pr["source"]
    live = project.check(number, sha, row["baseRef"], queued=True)
    if project.github:
        if merge_ready._queued(project.name, number) or pr["autoMerge"]:
            raise Refused("GitHub already has a pending merge")
        if pr["reviewDecision"] == "CHANGES_REQUESTED":
            raise Refused("reviewers requested changes")
    elif live.get("merge_when_pipeline_succeeds"):
        raise Refused("GitLab already has a pending merge")
    project.comment(number, sha, "pickup")
    return snapshot


def _finished_base(project: Project, row: dict) -> bool:
    """GitLab can keep a child on a branch whose MR already landed."""
    base = quote(row["baseRef"], safe="")
    tip = project.read(f"{project.root}/repository/branches/{base}").get("commit")
    if not isinstance(tip, dict) or not tip.get("id"):
        return False
    parents = project.pages(
        f"{project.root}/merge_requests?state=merged&scope=all&source_branch={base}"
        "&per_page=100"
    )
    return any(
        parent.get("sha") == tip["id"]
        and parent.get("source_branch") == row["baseRef"]
        and parent.get("target_branch") == row["default"]
        and parent.get("state") == "merged"
        and parent.get("source_project_id") == parent.get("target_project_id")
        and str(parent.get("target_project_id")) == row["source"]
        for parent in parents
    )


def sweep(
    process: bool,
    repo: str | None = None,
    submitted: set[tuple[str, int, str]] | None = None,
) -> list[dict]:
    """Discover first so a child can never authorize an unlisted parent."""
    rows: list[dict] = []
    targets = allowed()
    if repo is not None and repo not in targets:
        raise Refused(f"{repo} is not allowed")
    for name in [repo] if repo else targets:
        try:
            rows.extend(_reviews(Project(name)))
        except Refused as exc:
            rows.append({"repository": name, "status": "error", "reason": str(exc)})
    rows.sort(key=lambda r: (r.get("created", ""), r["repository"], r.get("number", 0)))
    if not process:
        for row in rows:
            if row["status"] == "queued":
                try:
                    Project(row["repository"]).check(
                        row["number"],
                        row["headSha"],
                        row["baseRef"],
                        queued=True,
                        comment=False,
                    )
                except Refused as exc:
                    row.update(status="blocked", reason=str(exc))
        return rows

    accepted = {}
    ready = []
    for row in rows:
        if row["status"] != "queued":
            continue
        if (
            submitted
            and (row["repository"], row["number"], row["headSha"]) in submitted
        ):
            row.update(status="blocked", reason="this head was already submitted")
            continue
        try:
            snapshot = _accept(row)
            if row["local"]:
                accepted[row["repository"], row["headRef"]] = row
            if row["baseRef"] == row["default"]:
                ready.append((row, snapshot))
            else:
                row["status"] = "waiting"
        except Refused as exc:
            row.update(status="blocked", reason=str(exc))

    # Link complete authorized chains before any parent can merge.
    open_heads = {(r["repository"], r["headRef"]) for r in rows if r.get("local")}
    for row in rows:
        if row["status"] != "waiting":
            continue
        project = Project(row["repository"])
        chain = [row]
        try:
            if (
                not project.github
                and row["local"]
                and (project.name, row["baseRef"]) not in open_heads
                and _finished_base(project, row)
            ):
                row.update(status="rebase", reason="parent merged", retarget=True)
                continue
            while chain[-1]["baseRef"] != row["default"]:
                parent = accepted.get((project.name, chain[-1]["baseRef"]))
                if not parent or parent in chain or not row["local"]:
                    raise Refused("base has no eligible queued parent")
                chain.append(parent)
            row["parent"] = chain[1]["number"]
            if project.github:
                for member in chain:
                    project.check(
                        member["number"],
                        member["headSha"],
                        member["baseRef"],
                        queued=True,
                    )
                stack_link.link(
                    [member["number"] for member in reversed(chain)],
                    repository=project.name,
                )
        except Refused as exc:
            row.update(status="blocked", reason=str(exc))

    for row, snapshot in ready:
        try:
            outcome = merge_ready._process(snapshot, row["default"], queued=True)
            if (
                outcome["status"] in ("repair", "conflict", "rebase")
                and not row["local"]
            ):
                raise Refused("cannot repair a fork automatically")
            row.update(outcome)
        except Refused as exc:
            row.update(status="blocked", reason=str(exc))
    return [r for r in rows if r["status"] not in ("unqueued", "excluded")]


def passes(watch: int | None, repo: str | None) -> Iterator[list[dict]]:
    path = ci_retry.path().with_name("worker.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("another queue worker is running") from None
        submitted: set[tuple[str, int, str]] = set()
        while True:
            rows = sweep(True, repo, submitted)
            yield rows
            if not watch:
                return
            current = {
                (r["repository"], r["number"], r["headSha"]): r["status"]
                for r in rows
                if r.get("headSha")
            }
            submitted.intersection_update(current)
            submitted.update(
                k for k, state in current.items() if state in ("merged", "enqueued")
            )
            options.log.clear()
            time.sleep(watch)
