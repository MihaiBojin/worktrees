"""Push the current branch or one explicit tag to the default remote.

The head branch is pushed as a fast-forward, and only where the remote's own
copy of `.releasetools.yaml` excepts `merge-by-pull-request`. A feature
branch the remote lacks is pushed with `--set-upstream`. One it has is
pushed over its remote copy under a lease that names the commit the fetch
just read, and only when two checks pass. The copy may hold commits the
branch lacks by patch-id that this clone never made: another clone's work,
or GitHub's rewrite of a stacked branch. The branch may still carry commits
the head branch already merged, as a stacked branch does after a naive
rebase once its parent was squashed. `--force-if-includes` is not passed:
with an explicit lease git ignores it, and the first check asks the
question it would have asked.
"""

from __future__ import annotations

import itertools
import os
import shlex
import uuid
from dataclasses import asdict, dataclass

from . import fast_forward, merged, new_branch, releasetools, render, sync
from . import repo as R
from .errors import Refused
from .git import git

# The convention a repository excepts to take changes without a pull request.
DIRECT = "merge-by-pull-request"


@git(
    "push --porcelain --no-follow-tags --set-upstream $remote $refspec",
    ok=(0, 1, 128),
    mutates=True,
)
def push_upstream(remote: str, refspec: str) -> None:
    """Send a branch the remote lacks, and track it."""


@git(
    "push --porcelain --no-follow-tags --force-with-lease=$lease $remote $refspec",
    ok=(0, 1, 128),
    mutates=True,
)
def push_over(lease: str, remote: str, refspec: str) -> None:
    """Replace a branch's remote copy, only while it is the commit named."""


@git("check-ref-format $ref", ok=(0, 1))
def tag_ref_format(ref: str) -> None:
    """Whether the complete tag ref has a valid name."""


@git("for-each-ref --format='%(refname)%00%(objectname)%00%(symref)' -- $ref")
def tag_object(ref: str) -> None:
    """Tag refs with their raw objects and symbolic targets."""


@git("$*config remote get-url --push --all -- $remote")
def push_urls(remote: str, config: tuple[str, ...] = ()) -> None:
    """Every resolved push destination of a named remote."""


@git(
    "$*config push --porcelain --no-follow-tags --recurse-submodules=no "
    "-- $remote $object^{object}:$ref",
    ok=(0, 1, 128),
    mutates=True,
)
def send_tag(remote: str, object: str, ref: str, config: tuple[str, ...]) -> None:
    """Create one remote tag from the captured object without replacing a tag."""


@dataclass
class Pushed:
    """What one run sent, or why it sent nothing."""

    branch: str
    remote: str
    destination: str
    pushed: str = ""  # the commit the remote copy is at now; empty when unchanged
    previous: str = ""  # the commit the remote copy was at; empty when absent
    refused: str = ""  # why nothing was pushed

    def data(self) -> dict:
        return asdict(self)


@dataclass
class TagPushed:
    """The tag object requested and the publication that was confirmed."""

    tag: str
    remote: str
    destination: str
    object: str
    pushed: str = ""
    previous: str = ""
    refused: str = ""

    def data(self) -> dict:
        return asdict(self)


class Rejected(Exception):
    """The push failed or its result could not be confirmed."""

    def __init__(self, result: Pushed | TagPushed) -> None:
        super().__init__(result.refused)
        self.result = result


class Withheld(Exception):
    """A check refused the push; `result` says what was read."""

    def __init__(self, result: Pushed | TagPushed, message: str) -> None:
        super().__init__(message)
        self.result = result


def push(
    replace: bool = False,
    repo: str | os.PathLike[str] | None = None,
    *,
    ff_only: bool = False,
    to: str | None = None,
) -> Pushed:
    """Push the current branch to the default remote after fetching it.

    `replace` lifts the check on commits only the remote copy holds, for a
    caller that has checked them.
    """
    if sync.offline():
        raise Refused(f"gw push uses the network, and {sync.OFFLINE} is set")
    branch = R.current_branch(repo=repo).value
    if not branch:
        raise Refused("HEAD is detached, so there is no branch to push")
    destination = branch if to is None else to
    if to is not None:
        checked = new_branch.check_ref_format(to, repo=repo)
        if not checked or checked.value != to or to.startswith("refs/"):
            raise Refused(f"invalid destination branch: {to!r}")
    remote = R.remote(repo=repo)
    if not remote:
        raise Refused("there is no default remote to push to")
    failures, _ = sync.fetch(repo)
    if failures:
        raise Refused("\n".join(failures))
    # The fetch can set the remote's HEAD where the clone had none.
    base = _head_ref(remote, repo)
    head_branch = R.ref_name(base).removeprefix(remote + "/")
    head = R.fetched_tip(remote, head_branch, repo)
    is_head = destination == head_branch
    if is_head:
        # Read from the remote's commit, so local work cannot permit itself.
        if not releasetools.excepts(DIRECT, head, repo):
            raise Refused(
                f"{render.branch(destination)} is the head branch, which takes "
                "changes through a pull request\n"
                f"{releasetools.CONFIG_FILE} on {remote}/{destination} does not list "
                f"{DIRECT} under conventions.except."
            )
        if replace:
            raise Refused("--replace is not allowed when pushing the head branch")
        ff_only = True

    local = f"refs/heads/{branch}"
    tip = R.local_sha(local, repo=repo).value
    target = f"refs/heads/{destination}"
    refspec = f"{local}:{target}"
    copy = head if is_head else R.fetched_tip(remote, destination, repo)
    result = Pushed(branch, remote, destination, previous=copy)
    if copy == tip:
        return result

    carried = merged.merged_part(tip, head, repo) if head and not is_head else []
    if carried:
        result.refused = "merged"
        raise Withheld(
            result,
            f"{render.branch(branch)} still carries {_commits(len(carried))} "
            f"{render.ref(R.ref_name(base))} already has, so pushing it would "
            f"put a merged change back in its request:{_listed(carried, repo)}\n"
            "gw fast-forward drops them",
        )

    if not copy:
        send = push_upstream if destination == branch else fast_forward.push_new
        sent = send(remote, refspec, repo=repo)
    else:
        made = made_here(local, head, repo)
        lost = [sha for sha in only_there(copy, tip, head, repo) if sha not in made]
        if lost and not replace:
            result.refused = "remote-only"
            advice = (
                "gw fast-forward takes a copy GitHub rewrote, or says what "
                "differs; gw push --replace pushes over them once each one is "
                "checked"
                if destination == branch
                else f"After checking each commit, use gw push --to "
                f"{shlex.quote(destination)} --replace to overwrite them."
            )
            raise Withheld(
                result,
                f"{render.ref(f'{remote}/{destination}')} holds {_commits(len(lost))} "
                f"{render.branch(branch)} lacks, so pushing it would delete "
                f"them:{_listed(lost, repo)}\n{advice}",
            )
        if ff_only:
            if not merged.is_ancestor(copy, tip, repo=repo):
                result.refused = "non-fast-forward"
                raise Withheld(
                    result, f"{remote}/{destination} is not an ancestor of {branch}"
                )
            sent = fast_forward.push_new(remote, refspec, repo=repo)
        else:
            sent = push_over(f"{target}:{copy}", remote, refspec, repo=repo)
    if not sent:
        result.refused = fast_forward.rejected(sent)
        raise Rejected(result)
    result.pushed = tip
    return result


def push_tag(tag: str, repo: str | os.PathLike[str] | None = None) -> TagPushed:
    """Publish one existing tag, preserving its object and the remote's tags."""
    if sync.offline():
        raise Refused(f"gw push uses the network, and {sync.OFFLINE} is set")
    ref = f"refs/tags/{tag}"
    if not tag_ref_format(ref, repo=repo):
        raise Refused(f"invalid tag name: {tag!r}")
    object = ""
    for line in tag_object(ref, repo=repo).lines:
        name, oid, symbolic = line.split("\0")
        if name == ref:
            if symbolic:
                raise Refused(f"{ref} is symbolic; an existing tag object is required")
            object = oid
    if not object:
        raise Refused(f"local tag {tag!r} does not exist")
    remote = R.remote(repo=repo)
    if not remote:
        raise Refused("there is no default remote to push to")
    if R.config_bool(f"remote.{remote}.mirror", repo=repo).value == "true":
        raise Refused(f"{remote} is a mirror remote; refusing tag publication")
    urls = push_urls(remote, repo=repo).lines
    if len(urls) != 1 or not urls[0]:
        raise Refused(f"{remote} must have exactly one push destination")
    destination = urls[0]
    # Git rewrites once, so strip a unique prefix to prevent a second rewrite.
    prefix = f"gw-push-tag:{uuid.uuid4().hex}:"
    pinned = prefix + destination
    config = (
        "-c",
        f"url..insteadOf={prefix}",
        "-c",
        f"remote.{remote}.url=",
        "-c",
        f"remote.{remote}.url={pinned}",
        "-c",
        f"remote.{remote}.pushurl=",
        "-c",
        f"remote.{remote}.pushurl={pinned}",
        "-c",
        f"remote.{remote}.mirror=false",
    )
    if push_urls(remote, config, repo=repo).lines != [destination]:
        raise Refused(
            f"could not pin {remote} to its push destination\n"
            "Tag publication requires Git 2.46 or newer."
        )
    result = TagPushed(tag, remote, destination, object)
    try:
        result.previous = R.advertised_object(remote, ref, repo, config=config)
    except Refused as exc:
        result.refused = "remote-unreadable"
        raise Withheld(result, str(exc)) from exc
    if result.previous == object:
        return result
    if result.previous:
        result.refused = "tag-conflict"
        raise Withheld(
            result,
            f"{remote} already holds {ref} at {result.previous}; "
            f"local object is {object}",
        )
    sent = send_tag(remote, object, ref, config, repo=repo)
    try:
        confirmed = R.advertised_object(remote, ref, repo, config=config)
    except Refused:
        confirmed = None
    if confirmed == object:
        result.pushed = object
    if not sent:
        reason = fast_forward.rejected(sent)
        if result.pushed:
            result.refused = f"tag published, but {reason}"
        elif confirmed is None:
            result.refused = f"publication-unconfirmed: {reason}"
        else:
            result.refused = reason
        raise Rejected(result)
    if not result.pushed:
        result.refused = "publication-unconfirmed"
        raise Rejected(result)
    return result


def _head_ref(remote: str, repo: str | os.PathLike[str] | None) -> str:
    """The full ref the head resolves to, such as `refs/remotes/origin/main`."""
    resolved = R.head(repo)
    if not resolved.ref:
        raise Refused(resolved.unresolved)
    return R.symbolic_ref(resolved.ref, repo=repo).value or resolved.ref


def only_there(
    copy: str, tip: str, head: str, repo: str | os.PathLike[str] | None = None
) -> list[str]:
    """The commits of the remote copy that neither the branch nor the head
    holds, by sha or by patch-id, oldest first.

    A commit of the copy's own merged part counts as held: the head has its
    change, though as a squash no single patch-id matches. A commit without
    a patch-id, including a merge or an empty commit, stays in the result
    unless one of those proofs accounts for it.
    """
    beyond = fast_forward.commits_beyond(copy, [tip, head], repo=repo).lines
    if not beyond:
        return []
    fork = merged.merge_base(copy, tip, repo=repo).value
    if not fork:
        return beyond
    theirs = {sha: pid for pid, sha in fast_forward.patch_order(fork, copy, repo)}
    known = {pid for pid, _ in fast_forward.patch_order(fork, tip, repo)}
    landed = merged.merge_base(copy, head, repo=repo).value if head else ""
    if landed:
        known |= {pid for pid, _ in fast_forward.patch_order(landed, head, repo)}
    done = set(merged.merged_part(copy, head, repo)) if head else set()
    return [
        sha
        for sha in beyond
        if sha not in done and (sha not in theirs or theirs[sha] not in known)
    ]


def made_here(
    ref: str, head: str, repo: str | os.PathLike[str] | None = None
) -> set[str]:
    """The commits this clone made on the branch `ref`, by its reflog, the
    head's aside.

    Each entry a commit, an amend, a cherry-pick, a revert, `git am` or a
    rebase wrote brings the commits its tip reaches and the entry before it
    does not, outside the head and outside what the entry built on: the
    commit a rebase went onto, which can be another clone's, and a committed
    merge's parents. A pull, a merge, a reset or the branch's creation
    brings commits made elsewhere, and none of those count. A commit of its
    own that a rebase or an amend here rewrote is the clone's to replace.
    """
    entries = [line.partition("\0") for line in merged.reflog(ref, repo=repo).lines]
    made: set[str] = set()
    for (sha, _, subject), (before, _, _) in itertools.pairwise(entries):
        if not subject.startswith((*merged.MADE, "rebase")):
            continue
        known = [before, head]
        # git writes `rebase (finish): refs/heads/NAME onto SHA`.
        onto = subject.rpartition(" onto ")[2]
        if subject.startswith("rebase") and merged._FULL_SHA.fullmatch(onto):
            known.append(onto)
        if subject.startswith("commit (merge)"):
            known.append(f"{sha}^@")
        made |= set(fast_forward.commits_beyond(sha, known, repo=repo).lines)
    return made


def _listed(commits: list[str], repo: str | os.PathLike[str] | None) -> str:
    """Each commit as a short sha and its subject, a line each."""
    lines = merged.subjects(commits, repo=repo).lines
    return "".join(
        f"\n  {sha[:7]} {subject}"
        for sha, _, subject in (line.partition("\0") for line in lines)
    )


def _commits(n: int) -> str:
    return f"{n} commit" if n == 1 else f"{n} commits"
