"""Merge the fetched target of the checked-out branch's review."""

from __future__ import annotations

import os
from functools import cache
from pathlib import Path

from . import branch_forge, fast_forward, merged, sync
from . import repo as R
from .errors import Refused
from .git import git


@git("diff --no-relative --no-renames --name-only --diff-filter=AT -z HEAD $sha")
def added_paths(sha: str) -> None:
    """Paths the target adds or changes to another file type."""


def _protect_ignored(target: str, ignored: list[str]) -> None:
    if not ignored:
        return
    root = Path(R.toplevel().value)

    @cache
    def identity(path: Path) -> tuple[int, int] | None:
        try:
            entry = (root / path).lstat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        return entry.st_dev, entry.st_ino

    entries = [Path(name) for name in ignored]
    names = {identity(name) for name in entries} - {None}
    directories = {identity(parent) for name in entries for parent in name.parents}
    directories.discard(None)
    for path in added_paths(target).out.split("\0")[:-1]:
        item = Path(path)
        if identity(item) in names or identity(item) in directories:
            raise Refused(f"the target would overwrite ignored data at {path}")
        if any(identity(part) in names for part in item.parents) and (
            os.path.lexists(root / item)
            or any(
                (root / part).is_symlink() or (root / part).is_file()
                for part in item.parents
            )
        ):
            raise Refused(f"the target would overwrite ignored data at {path}")


@git(
    "merge --ff --no-squash --commit --no-autostash "
    "--no-overwrite-ignore --no-edit $sha",
    ok=(0, 1, 128),
    mutates=True,
    env={"LC_ALL": "C"},
)
def merge_target(sha: str) -> None:
    """Merge the exact fetched commit."""


@git("merge --continue", ok=(0, 1, 128), mutates=True, env={"GIT_EDITOR": "true"})
def continue_merge() -> None:
    """Commit the resolved merge with the configured signing key."""


@git("merge --abort", ok=(0, 1, 128), mutates=True)
def abort_merge() -> None:
    """Restore the clean checkout where this merge started."""


def _request(branch: str, remote: str) -> branch_forge.Request | None:
    answered, row = branch_forge.fetch_request(branch, remote)
    if not answered or (
        row
        and (
            row.source_branch != branch
            or not row.source_verified
            or row.source_repository.lower() != row.repository.lower()
            or not branch_forge.identified(row, remote)
        )
    ):
        raise Refused(f"could not verify the review for {branch}")
    return row


def _target(branch: str, remote: str, head: str, before: str) -> str:
    base = R.fetched_tip(remote, head)
    if not base:
        raise Refused(f"the fetch did not establish {remote}/{head}")
    copy = R.fetched_tip(remote, branch)
    if copy and not merged.is_ancestor(copy, before):
        raise Refused(
            "the fetched branch has diverged; merge mode preserves its history"
        )
    if not branch_forge.provider(remote):
        return base
    review = _request(branch, remote)
    if not review:
        return base
    if review.state not in fast_forward.OPEN:
        raise Refused(f"the newest review for {branch} is {review.state}")
    if not copy or review.source_sha != copy or not review.target_branch:
        raise Refused(
            "the review head or target could not be verified against the fetch"
        )
    parent = review.target_branch
    if parent == head:
        if merged.merged_part(before, base):
            raise Refused(f"{branch} carries commits already merged into {head}")
        return base
    below = _request(parent, remote)
    tip = R.fetched_tip(remote, parent)
    if not tip or (below and tip != below.source_sha):
        raise Refused(f"could not verify the fetched target {parent}")
    if below is None or below.state in fast_forward.OPEN:
        return tip
    if (
        below.state != "MERGED"
        or not below.merge_sha
        or not merged.is_ancestor(below.merge_sha, base)
    ):
        raise Refused(f"could not establish where {parent} merged")
    if not merged.is_ancestor(tip, base):
        raise Refused(
            f"{parent} was squashed or rewritten; merge mode cannot drop its commits"
        )
    answered, member = branch_forge.in_stack(branch, remote)
    if not answered or member:
        raise Refused("could not rule out a native stack rewrite")
    if not branch_forge.retarget(review, head, remote):
        raise Refused(f"could not retarget the review to {head}")
    return base


def update(action: str | None) -> dict:
    merge_head, *other = map(Path, fast_forward.operation_heads().lines)
    gitdir = merge_head.parent
    marker = gitdir / "worktrees-update-merge"
    operations = [
        *other,
        *map(Path, fast_forward.rebase_dirs().lines),
        gitdir / "sequencer",
        gitdir / "BISECT_START",
    ]
    if any(path.exists() for path in operations):
        raise Refused("a Git operation is already in progress")
    branch = R.current_branch().value
    before = R.local_sha("HEAD").value
    if action:
        # A later merge of the same SHA writes a different MERGE_HEAD file.
        if (
            not merge_head.exists()
            or not marker.exists()
            or not marker.samefile(merge_head)
        ):
            raise Refused("there is no merge started by gw update to finish")
        target = merge_head.read_text().strip()
        command = abort_merge if action == "abort" else continue_merge
        run = command()
        result = "aborted" if action == "abort" else "merged"
    else:
        if merge_head.exists():
            raise Refused("a merge is already in progress")
        status = R.status_of(".")
        if not branch or status.dirty:
            raise Refused("gw update requires a clean checkout on a branch")
        remote = R.remote()
        if not remote or sync.offline():
            raise Refused("gw update requires a fetch from the default remote")
        failures, _ = sync.fetch()
        if failures:
            raise Refused("\n".join(failures))
        head = R.head()
        if not head.target:
            raise Refused(head.unresolved)
        if head.branch == branch:
            raise Refused("use gw fast-forward to synchronize the head branch")
        target = _target(branch, remote, head.branch, before)
        if (
            merge_head.exists()
            or any(path.exists() for path in operations)
            or R.current_branch().value != branch
            or R.local_sha("HEAD").value != before
        ):
            raise Refused("the checkout changed during the update")
        status = R.status_of(".")
        if status.dirty:
            raise Refused("the checkout changed during the update")
        _protect_ignored(target, status.ignored)
        marker.unlink(missing_ok=True)
        run = merge_target(target)
        # Git writes MERGE_HEAD before signing. Other fatal exits can belong
        # to a merge that started between the checkout check and the command.
        failed_commit = run.code == 128 and run.err.rstrip().endswith(
            "fatal: failed to write commit object"
        )
        if (
            (run.code == 1 or failed_commit)
            and merge_head.exists()
            and merge_head.read_text().strip() == target
        ):
            os.link(merge_head, marker)
        result = "merged" if before != R.local_sha("HEAD").value else "current"

    paths = fast_forward._unmerged(None)
    if not run:
        if (
            not marker.exists()
            or not merge_head.exists()
            or not marker.samefile(merge_head)
            or not paths
        ):
            raise Refused(run.err.strip() or "Git could not finish the merge")
        result = "conflict"
    elif action:
        marker.unlink()
    return {
        "operation": "merge",
        "result": result,
        "branch": branch,
        "previous": before,
        "target": target,
        "sha": R.local_sha("HEAD").value,
        "paths": paths,
    }
