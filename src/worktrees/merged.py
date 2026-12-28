"""Is a branch's change already in the head branch?

`git branch --merged` answers for the merge git can see. Most branches now end
in a squash, which rewrites their commits into one, so git sees a branch whose
commits appear nowhere in the head branch: the same shape as a branch nobody
ever merged. Reaping on that reading loses work; refusing on it means never
reaping anything.

By hand the two are indistinguishable. `squashed` and `unmerged` both report
NOT merged and both sit one commit ahead. Opposite correct actions, no signal
between them.
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import re
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, ParamSpec, TypeVar

from . import repo as R
from .errors import MissingObjects
from .git import Run, git

if TYPE_CHECKING:  # annotations only
    from . import branch_forge

# Set when a proof needed an object this partial clone lacks, so the command
# can say once why those branches are unknown.
lacking = threading.Event()
LACKING = "this partial clone lacks objects the proof needs"

# Answers about objects named by full SHA, kept while one assessment runs. A
# commit's tree, the merge base of two commits and the patch-ids of a range
# are facts about those objects, so every worktree asking the same question
# takes the first answer rather than a git process of its own. Only inside
# `reuse()`: a command that fetches can make an object appear that a moment
# ago was missing, and an answer kept from before would be stale.
_kept: dict[tuple[object, ...], object] | None = None
_kept_lock = threading.Lock()
_FULL_SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
P = ParamSpec("P")
T = TypeVar("T")


# The proofs an assessment found, kept in the Git common directory from one
# run to the next. Each is a fact about two commits named by full SHA, the
# branch's and the head's, so it never goes stale; the file holds one head's
# proofs and starts again when the head moves, which is what bounds it.
_PROOFS = "git-worktrees-proofs.json"
# The proof rules a file was written under. A file with any other value,
# none included, is asked again: under rule 1 a patch-id ignored whitespace,
# so a branch differing from the head only in indentation read as merged.
# Under rule 2 a reflog commit's change was in the head by patch-id alone.
_RULES = 3


class _Proofs:
    """One repository's proofs for one head commit, read once and saved once."""

    def __init__(self, repo: str | os.PathLike[str] | None) -> None:
        common = R.shared_dir(repo)
        self.path = os.path.join(common, _PROOFS) if common else ""
        # A partial clone answers no for an object it lacks, and a fetch can
        # bring that object without moving the head, so a no is kept only in
        # a full clone.
        self.partial = R.partial(repo)
        self.head = ""
        self.kinds: dict[str, dict[str, object]] = {}
        self.changed = False
        try:
            with open(self.path) as stream:
                found = json.load(stream)
        except (OSError, ValueError):
            return
        if (
            not isinstance(found, dict)
            or found.get("rules") != _RULES
            or not isinstance(found.get("head"), str)
        ):
            return
        self.head = found["head"]
        # Malformed data has no authority: an entry that is not the shape
        # this module wrote is asked again.
        valid: dict[str, Callable[[object], bool]] = {
            "proof": lambda v: v is None or _proof(v) is not None,
            "change": lambda v: isinstance(v, bool),
            "stack": lambda v: isinstance(v, bool),
            "squashed": lambda v: isinstance(v, bool),
        }
        for kind, check in valid.items():
            entries = found.get(kind)
            if isinstance(entries, dict):
                self.kinds[kind] = {k: v for k, v in entries.items() if check(v)}

    def get(self, kind: str, head: str, sha: str) -> tuple[bool, object]:
        with _kept_lock:
            entries = self.kinds.get(kind, {}) if head == self.head else {}
            return sha in entries, entries.get(sha)

    def put(self, kind: str, head: str, sha: str, answer: object) -> None:
        if not answer and self.partial:
            return
        with _kept_lock:
            if head != self.head:
                self.head, self.kinds = head, {}
            self.kinds.setdefault(kind, {})[sha] = answer
            self.changed = True

    def save(self) -> None:
        """Replace the file in one step. A failure loses a cache and no more."""
        if not self.changed or not self.path:
            return
        temporary = ""
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                dir=os.path.dirname(self.path),
                prefix=_PROOFS + ".",
                delete=False,
            ) as stream:
                temporary = stream.name
                json.dump(
                    {"head": self.head, "rules": _RULES, **self.kinds},
                    stream,
                    sort_keys=True,
                )
                stream.write("\n")
            os.replace(temporary, self.path)
            temporary = ""
        except OSError:
            pass
        finally:
            if temporary:
                with contextlib.suppress(OSError):
                    os.unlink(temporary)


def _proof(value: object) -> tuple[str, str] | None:
    """A saved proof and why, or None for anything that is not one. A list
    once it has been through the file."""
    if (
        isinstance(value, list | tuple)
        and len(value) == 2
        and value[0] in ("ancestry", "squash", "content")
        and isinstance(value[1], str)
    ):
        return value[0], value[1]
    return None


def _proofs(repo: str | os.PathLike[str] | None) -> _Proofs | None:
    """This repository's saved proofs, inside an assessment; None outside one."""
    if _kept is None:
        return None
    where = None if repo is None else os.fspath(repo)
    found = _recall(("proofs", where), lambda: _Proofs(repo))
    assert isinstance(found, _Proofs)
    return found


def _saved(
    kind: str,
    sha: str,
    head: str,
    repo: str | os.PathLike[str] | None,
    ask: Callable[[], object],
) -> object:
    """A saved answer about `sha` against `head`, or the one `ask` gives now.

    Only for full SHAs and only inside an assessment. `gw fast-forward` asks
    outside one: it fetches, and an object missing a moment ago can appear.
    """
    store = None
    if _FULL_SHA.fullmatch(sha) and _FULL_SHA.fullmatch(head):
        store = _proofs(repo)
    if store is None:
        return ask()
    found, answer = store.get(kind, head, sha)
    if not found:
        answer = ask()
        store.put(kind, head, sha, answer)
    return answer


@contextmanager
def reuse() -> Iterator[None]:
    """Keep answers about immutable objects until the block ends."""
    global _kept
    outer = _kept
    _kept = {} if outer is None else outer
    try:
        yield
    finally:
        if outer is None:
            for kept in list(_kept.values()):
                if isinstance(kept, _Proofs):
                    kept.save()
        _kept = outer


def reusing(fn: Callable[P, T]) -> Callable[P, T]:
    """Run `fn` inside `reuse()`, for an assessment as a whole."""

    @functools.wraps(fn)
    def call(*args: P.args, **kwargs: P.kwargs) -> T:
        with reuse():
            return fn(*args, **kwargs)

    return call


def _recall(key: tuple[object, ...], ask: Callable[[], object]) -> object:
    kept = _kept
    if kept is None:
        return ask()
    with _kept_lock:
        if key in kept:
            return kept[key]
    answer = ask()
    if not isinstance(answer, Run) or answer.code in (0, 1):
        # Not a failure: 128 can mean an object this clone lacks.
        with _kept_lock:
            return kept.setdefault(key, answer)
    return answer


def _by_sha(fn: Callable[..., Run]) -> Callable[..., Run]:
    """Keep a git call's answer while `reuse()` holds, for full SHAs only."""

    @functools.wraps(fn)
    def call(*shas: str, repo: str | os.PathLike[str] | None = None) -> Run:
        if _kept is None or not all(_FULL_SHA.fullmatch(s) for s in shas):
            return fn(*shas, repo=repo)
        where = None if repo is None else os.fspath(repo)
        answer = _recall((fn.__name__, shas, where), lambda: fn(*shas, repo=repo))
        assert isinstance(answer, Run)
        return answer

    return call


# What a branch's commits say about it: the reason a row carries when nothing
# about its checkout decides it first.
MERGED = "merged"
UNUSED = "unused"
STALE = "stale"
CLOSED = "closed"
OPEN = "open"
PUSHED = "pushed"
UNPUSHED = "unpushed"
UNKNOWN = "unknown"

# Reflog subjects that record a commit made on the branch, as opposed to one
# that only moved it: a fast-forward, a reset or a rebase's finish.
MADE = ("commit", "cherry-pick", "revert", "am:")


@git("merge-base --is-ancestor $ref $head", ok=(0, 1))
def is_ancestor(ref: str, head: str) -> None:
    """Non-zero means 'no', not 'broken'."""


@_by_sha
@git("merge-base $a $b", ok=(0, 1, 128))
def merge_base(a: str, b: str) -> None:
    """The commit two refs last had in common."""


@_by_sha
@git("rev-parse $ref^{tree}", ok=(0, 128))
def tree_of(ref: str) -> None:
    """The tree a ref points at."""


@git(
    "diff --no-ext-diff --no-textconv --no-renames --full-index --binary "
    "--no-color --no-relative --ignore-submodules=none --submodule=short "
    "--unified=3 --inter-hunk-context=0 --diff-algorithm=myers "
    "--no-indent-heuristic $base $tip --",
    env={"GIT_DIFF_OPTS": ""},
)
def combined_patch(base: str, tip: str) -> None:
    """The branch's combined patch from its merge base."""


@git(
    "log --no-merges --format=%H -p --no-ext-diff --no-textconv --no-renames "
    "--full-index --binary --no-color --no-relative --ignore-submodules=none "
    "--submodule=short --unified=3 --inter-hunk-context=0 --diff-algorithm=myers "
    "--no-indent-heuristic $base..$head --",
    env={"GIT_DIFF_OPTS": ""},
)
def upstream_patches(base: str, head: str) -> None:
    """Individual upstream patches after the common ancestor."""


# Whitespace counts: two patches that differ only in indentation are two
# programs in Python, YAML or a Makefile. `--verbatim` implies `--stable`.
@git("patch-id --verbatim")
def patch_ids() -> None:
    """Patch identities read from standard input."""


def squash_matches(
    ref: str,
    head: str,
    repo: str | os.PathLike[str] | None = None,
    upstream: dict[str, set[str]] | None = None,
) -> bool:
    """Compare a pinned commit's combined patch with the head branch.

    `upstream` keeps the head's patch-ids by merge base, for a caller asking
    about several commits of one branch.
    """

    base = merge_base(head, ref, repo=repo)
    if not base or not base.out.strip():
        return False

    tree = tree_of(ref, repo=repo)
    if not tree or not tree.out.strip():
        return False

    # A branch leaving the head branch's tree exactly as it found it has
    # nothing left to contribute, whatever its history says.
    head_tree = tree_of(head, repo=repo)
    if head_tree and head_tree.out.strip() == tree.out.strip():
        return True

    return _patch_landed(base.out.strip(), ref, head, repo, upstream)


def _patch_landed(
    base: str,
    tip: str,
    head: str,
    repo: str | os.PathLike[str] | None,
    upstream: dict[str, set[str]] | None,
) -> bool:
    """The combined patch from the merge base `base` to `tip` is one of the
    head's. An empty patch is not: its commits can hold reverted work."""
    if not base:
        return False
    ids = patch_ids(input=combined_patch(base, tip, repo=repo).out, repo=repo).lines
    return bool(ids) and ids[0].split()[0] in _upstream_ids(base, head, repo, upstream)


def _upstream_ids(
    fork: str,
    head: str,
    repo: str | os.PathLike[str] | None,
    upstream: dict[str, set[str]] | None,
) -> set[str]:
    """The patch-ids of the head's commits after `fork`, kept in `upstream`."""
    known = {} if upstream is None else upstream
    if fork not in known:

        def ask() -> set[str]:
            patches = upstream_patches(fork, head, repo=repo).out
            return {
                line.split()[0] for line in patch_ids(input=patches, repo=repo).lines
            }

        if _FULL_SHA.fullmatch(fork) and _FULL_SHA.fullmatch(head):
            where = None if repo is None else os.fspath(repo)
            found = _recall(("upstream", fork, head, where), ask)
            assert isinstance(found, set)
            known[fork] = found
        else:
            known[fork] = ask()
    return known[fork]


@_by_sha
@git("merge-base --all $a $b", ok=(0, 1))
def merge_bases(a: str, b: str) -> None:
    """Every best common ancestor; none for unrelated histories."""


@git(
    "diff-tree --no-commit-id --no-ext-diff --no-renames "
    "--ignore-submodules=none -r --name-only -z $a $b --"
)
def changed_paths(a: str, b: str) -> None:
    """Paths whose objects or modes differ between two commits."""


def content_matches(
    tip: str, head: str, repo: str | os.PathLike[str] | None = None
) -> bool:
    """Every path the branch changes has its final state on the head branch."""
    bases = merge_bases(tip, head, repo=repo).lines
    if len(bases) != 1:
        return False
    touched = set(changed_paths(bases[0], tip, repo=repo).out.split("\0")) - {""}
    different = set(changed_paths(tip, head, repo=repo).out.split("\0")) - {""}
    return touched.isdisjoint(different)


def stack_matches(
    tip: str, head: str, repo: str | os.PathLike[str] | None = None
) -> bool:
    """Every commit of the branch is in the head as one squash per request of
    a stack: from the fork, each run of commits up to the tip has the patch-id
    of a head commit, and the next run starts where one ends.

    For a branch stacked on another whose request landed first, and which was
    not rebased here before its own landed.
    """
    fork = merge_base(head, tip, repo=repo).value
    if not fork:
        return False
    upstream = _upstream_ids(fork, head, repo, None)
    landed = [fork]
    # shortcut: a diff and a patch-id per commit; feed every diff to one
    # `git patch-id` if long unmerged branches make an assessment slow.
    for commit in reversed(own_commits(head, tip, repo=repo).lines):
        if any(_run_in(start, commit, upstream, repo) for start in reversed(landed)):
            landed.append(commit)
    return landed[-1] == tip


def _run_in(
    start: str, end: str, upstream: set[str], repo: str | os.PathLike[str] | None
) -> bool:
    """The change from `start` to `end` is one of the head's patches."""
    ids = patch_ids(input=combined_patch(start, end, repo=repo).out, repo=repo)
    # A run that changes nothing has nothing to lose.
    return not ids.lines or ids.lines[0].split()[0] in upstream


@git("rev-list --first-parent $head")
def first_parent_history(head: str) -> None:
    """Every commit on the assessed head's first-parent history."""


@git("rev-list --topo-order $head..$tip")
def own_commits(head: str, tip: str) -> None:
    """The branch's commits the head lacks, newest first."""


@git("for-each-ref --count=1 --format=%(refname) --contains $sha refs/remotes/")
def remote_holding(sha: str) -> None:
    """A remote-tracking ref that holds the commit, if one does."""


@git("reflog show --format=%H%x00%gs $ref --", ok=(0, 128))
def reflog(ref: str) -> None:
    """A ref's reflog, newest first: each commit, then what moved the ref there."""


@git("config --get core.logAllRefUpdates", ok=(0, 1))
def logs_ref_updates() -> None:
    """`false` when git writes no reflog for a branch."""


@git("rev-list $*commits --not --all $*kept")
def unreachable(commits: list[str], kept: list[str]) -> None:
    """The commits these reach that no ref, worktree HEAD or `kept` one does."""


@git("rev-parse --verify --quiet $commit^1", ok=(0, 1))
def first_parent(commit: str) -> None:
    """The commit's first parent; nothing for a root commit."""


@git("show --no-patch --format=%H%x00%s $*commits")
def subjects(commits: list[str]) -> None:
    """Each commit and its subject."""


def reflog_shas(ref: str, repo: str | os.PathLike[str] | None = None) -> list[str]:
    """Every commit a ref's reflog names, once each."""
    entries = reflog(ref, repo=repo)
    return list(dict.fromkeys(line.split("\0")[0] for line in entries.lines))


def first_parent_reason(
    branch: str, repo: str | os.PathLike[str] | None = None
) -> tuple[str, str]:
    """Whether a branch whose tip is on the head's first-parent history was used.

    Its reflog tells a fresh branch from one whose commits went in by
    fast-forward. With no reflog left, every commit the branch reaches is
    still in the head, so nothing is lost by removing it.
    """
    entries = reflog(f"refs/heads/{branch}", repo=repo).lines if branch else []
    if any(line.split("\0", 1)[-1].startswith(MADE) for line in entries):
        return MERGED, "commits made on it are on the head ref's first-parent history"
    if entries or not branch or logs_ref_updates(repo=repo).value == "false":
        return UNUSED, "its tip is on the head ref's first-parent history"
    return STALE, (
        "its tip is on the head ref's first-parent history, and no reflog is "
        "left to say it was used"
    )


def reflog_only(
    lose: list[str],
    keep: list[str],
    head: str,
    repo: str | os.PathLike[str] | None = None,
    upstream: dict[str, set[str]] | None = None,
) -> tuple[tuple[str, str], ...]:
    """The commits only the reflogs being deleted reach, whose change the head
    lacks, each with its subject.

    `lose` names the commits of the reflogs a removal deletes, `keep` those of
    the reflogs it leaves. A commit counts as in the head when `change_in`
    says so, or when it is part of a branch the head has as one squash: itself
    or a descendant among these commits is the tip whose combined patch
    landed. One this partial clone cannot read counts as missing.
    """
    commits = unreachable(lose, keep, repo=repo).lines if lose else []
    left = commits
    try:
        left = [c for c in commits if not change_in(c, head, repo, upstream)]
        if left:
            # Every commit is asked, since the tip's own change is often in
            # the head and so not in `left`.
            tips = [c for c in commits if _squashed(c, head, repo, upstream)]
            outside = unreachable(left, keep + tips, repo=repo).lines if tips else left
            left = [c for c in left if c in outside]
    except MissingObjects:
        lacking.set()
    if not left:
        return ()
    return tuple(
        (sha, subject)
        for sha, _, subject in (
            line.partition("\0") for line in subjects(left, repo=repo).lines
        )
    )


def _squashed(
    commit: str,
    head: str,
    repo: str | os.PathLike[str] | None,
    upstream: dict[str, set[str]] | None,
) -> bool:
    """The commit is the tip of a branch the head has as one squash.

    `squash_matches` also takes a tree equal to the head's, which says nothing
    about the commits below: a branch can add work and revert it.
    """

    def ask() -> bool:
        base = merge_base(head, commit, repo=repo).value
        return _patch_landed(base, commit, head, repo, upstream)

    return bool(_saved("squashed", commit, head, repo, ask))


def change_in(
    commit: str,
    head: str,
    repo: str | os.PathLike[str] | None = None,
    upstream: dict[str, set[str]] | None = None,
) -> bool:
    """The commit's own change is in the head: its patch-id is there since it
    forked, or merging it into the head leaves the head's tree as it is."""
    return bool(
        _saved(
            "change",
            commit,
            head,
            repo,
            lambda: _change_in(commit, head, repo, upstream),
        )
    )


def _change_in(
    commit: str,
    head: str,
    repo: str | os.PathLike[str] | None,
    upstream: dict[str, set[str]] | None,
) -> bool:
    base = merge_base(head, commit, repo=repo).value
    parent = first_parent(commit, repo=repo).value
    if not base or not parent:
        return False
    ids = patch_ids(input=combined_patch(parent, commit, repo=repo).out, repo=repo)
    if not ids.lines:
        # It changes nothing, so nothing of it can be lost.
        return True
    if ids.lines[0].split()[0] in _upstream_ids(base, head, repo, upstream):
        return True
    # An amended draft's patch is not the head's, though its change may be.
    merge = merged_tree(parent, head, commit, repo=repo)
    return merge.code == 0 and merge.lines[:1] == [tree_of(head, repo=repo).value]


# Writes the tree and touches no checkout. 1 is a conflict; 129 is git before
# 2.40, which lacks --merge-base, and proves nothing.
@git("merge-tree --write-tree --merge-base=$base $onto $commit", ok=(0, 1, 129))
def merged_tree(base: str, onto: str, commit: str) -> None:
    """The tree `commit`'s changes since `base` make on `onto`."""


def branch_proof(
    branch: str,
    sha: str,
    head: str,
    head_branch: str,
    remote: str,
    ask_forge: bool,
    first_parents: set[str],
    repo: str | os.PathLike[str] | None = None,
    live: branch_forge.Request | None = None,
) -> tuple[str, str, str, dict | None]:
    """The same pinned tip and head yield the same completion evidence.

    `live` is a request read from the forge in this run, for a caller that
    must not trust the cache; `ask_forge` reads the cache otherwise.
    """
    from . import branch_forge

    if not head:
        return UNKNOWN, "the head ref does not resolve", "", None
    request = live or (
        branch_forge.request_for(branch, remote, sha, repo)
        if branch and remote and ask_forge
        else None
    )
    data = request.data() if request is not None else None
    invalid = ""
    if request is not None and request.state == "MERGED":
        invalid = request.unverified_reason(branch, sha, head_branch, first_parents)
        if not invalid:
            commit = tree_of(request.merge_sha, repo=repo)
            if not commit:
                invalid = "the request's merge commit is not available locally"
            elif is_ancestor(request.merge_sha, head, repo=repo):
                return (
                    MERGED,
                    f"{request.noun} #{request.number} merged this tip "
                    + request.merged_into(head_branch),
                    "forge",
                    data,
                )
            else:
                invalid = "the request's merge commit is not in the head branch"
    if sha in first_parents:
        return (
            UNUSED,
            "its tip is on the head ref's first-parent history",
            "first-parent",
            data,
        )
    try:
        found = _local_proof(sha, head, repo) or _stack_proof(sha, head, repo)
    except MissingObjects:
        lacking.set()
        return UNKNOWN, LACKING, "", data
    if found:
        return MERGED, found[1], found[0], data
    if invalid:
        return UNKNOWN, invalid, "", data
    if not merge_bases(sha, head, repo=repo).lines:
        return UNKNOWN, "no common history with the head branch", "", data
    if request is not None and request.state == "CLOSED":
        noun = f"{request.noun} #{request.number}"
        return CLOSED, f"{noun} was closed without merging this tip", "", data
    if request is not None and request.state == "OPEN":
        return OPEN, f"{request.noun} #{request.number} is open for this tip", "", data
    if remote_holding(sha, repo=repo).value:
        return PUSHED, "its commits are on a remote, not in the head branch", "", data
    return UNPUSHED, "its commits are only here, not in the head branch", "", data


def boundary(
    tip: str, head: str, repo: str | os.PathLike[str] | None = None
) -> tuple[str, str, str] | None:
    """The newest commit below the tip whose change the head already has.

    For a branch whose first commits were squash-merged and which went on
    afterwards. Asked from the tip down, because the answer is not monotone:
    the first commit of a squashed pair is not upstream on its own, while the
    pair is. Returns the commit, its proof and why, or None when no commit
    below the tip is proved, or when this partial clone lacks what a proof
    needs, which leaves the branch to an ordinary rebase.
    """
    return _newest_proved(own_commits(head, tip, repo=repo).lines[1:], head, repo)


def merged_part(
    tip: str, head: str, repo: str | os.PathLike[str] | None = None
) -> list[str]:
    """The commits of `head..tip` whose change the head already has, newest
    first: the newest one proved, the tip included, and every commit below it.

    Empty when none is proved, or when this partial clone lacks what a proof
    needs.
    """
    found = _newest_proved(own_commits(head, tip, repo=repo).lines, head, repo)
    return own_commits(head, found[0], repo=repo).lines if found else []


def _newest_proved(
    commits: list[str], head: str, repo: str | os.PathLike[str] | None
) -> tuple[str, str, str] | None:
    """The first of `commits`, newest first, with a local proof, its proof and
    why."""
    upstream: dict[str, set[str]] = {}
    for commit in commits:
        try:
            found = _local_proof(commit, head, repo, upstream)
        except MissingObjects:
            lacking.set()
            return None
        if found:
            return commit, found[0], found[1]
    return None


def _local_proof(
    sha: str,
    head: str,
    repo: str | os.PathLike[str] | None,
    upstream: dict[str, set[str]] | None = None,
) -> tuple[str, str] | None:
    """The first local proof that the tip's change is in the head, if any."""
    found = _saved("proof", sha, head, repo, lambda: _prove(sha, head, repo, upstream))
    return _proof(found)


def _stack_proof(
    sha: str, head: str, repo: str | os.PathLike[str] | None
) -> tuple[str, str] | None:
    """The tip's stack proof, for a tip no local proof settles. Asked of the
    tip alone: asked of every commit, as `_newest_proved` would, each walk
    repeats the one below it."""
    if _saved("stack", sha, head, repo, lambda: stack_matches(sha, head, repo)):
        return "squash", "each request of its stack is a squash in the head branch"
    return None


def _prove(
    sha: str,
    head: str,
    repo: str | os.PathLike[str] | None,
    upstream: dict[str, set[str]] | None,
) -> tuple[str, str] | None:
    if is_ancestor(sha, head, repo=repo):
        return "ancestry", "its tip is an ancestor of the head branch"
    if squash_matches(sha, head, repo=repo, upstream=upstream):
        return "squash", "its tree or combined patch is already in the head branch"
    if content_matches(sha, head, repo=repo):
        return "content", "every changed path matches the head branch"
    return None
