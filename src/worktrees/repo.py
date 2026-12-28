"""What this repository is: its worktrees, its remote, its head branch."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from .git import Refused, git

# --------------------------------------------------------------------------
# the git calls
# --------------------------------------------------------------------------


@git(
    "config --null --get-regexp "
    "'^(extensions[.]partialclone|remote[.].*[.](promisor|partialclonefilter))$'",
    ok=(0, 1),
)
def partial_clone_config() -> None:
    """Promisor settings, including older filter-only configurations."""


@git("--version")
def git_version() -> None:
    """The installed Git release, without reading repository objects."""


def partial(repo: str | os.PathLike[str] | None = None) -> bool:
    """Whether this clone leaves objects on a promisor remote."""
    values = {}
    for record in partial_clone_config(repo=repo).out.split("\0"):
        if record:
            key, separator, value = record.partition("\n")
            values[key] = value if separator else None
    return any(
        not key.endswith(".promisor")
        or value is None
        or value.lower() not in ("", "false", "no", "off", "0")
        for key, value in values.items()
    )


def require_offline_git() -> None:
    """Refuse implicit object retrieval on unpatched partial clones."""
    if not partial():
        return
    import re

    version = git_version().out.strip()
    match = re.search(r"\b(\d+)\.(\d+)\.(\d+)\b", version)
    if match:
        major, minor, patch = map(int, match.groups())
        # Patch prefetch honors the lazy-fetch guard on these maintenance releases.
        floors = {39: 4, 40: 2, 41: 1, 42: 2, 43: 4, 44: 1}
        if (major, minor, patch) >= (2, 45, 1) or (
            major == 2 and minor in floors and patch >= floors[minor]
        ):
            return
    raise Refused(
        f"this partial clone needs a newer Git than {version}\n"
        "Reading its objects offline requires Git 2.45.1 or a patched "
        "maintenance release."
    )


@git("worktree list --porcelain -z")
def worktree_list() -> None:
    """Every worktree, NUL-delimited."""


@git("for-each-ref --format='%(refname:strip=2)%00%(objectname)' refs/heads/")
def local_tips() -> None:
    """Every local branch and its tip, including checked-out branches."""


@git("remote")
def remotes() -> None:
    """The names of every remote."""


@git("remote -v")
def remote_verbose() -> None:
    """Each remote's fetch and push URL, with url.insteadOf applied."""


def remote_urls(repo: str | os.PathLike[str] | None = None) -> list[tuple[str, str]]:
    """Every remote and where it fetches from, as `short_url` writes it."""
    seen: list[tuple[str, str]] = []
    for line in remote_verbose(repo=repo).lines:
        name, _, rest = line.partition("\t")
        url, _, kind = rest.rpartition(" ")
        if kind == "(fetch)" and url:
            seen.append((name, short_url(url)))
    return seen


def short_url(url: str) -> str:
    """host/owner/repo, whichever way the URL spells it.

    `git@github.com:org/repo.git`, `ssh://git@github.com:22/org/repo` and
    `https://user:token@github.com/org/repo.git` are all
    `github.com/org/repo`. The user, any password or token and the port are
    dropped, which is also what keeps a credential out of the terminal. A
    local path is shown as it is, less a trailing `.git`.
    """
    from urllib.parse import urlsplit

    text = url.strip().rstrip("/").removesuffix(".git")
    if "://" in text:
        parts = urlsplit(text)
        if parts.scheme == "file":
            return parts.path
        return f"{parts.hostname or ''}{parts.path}"
    host, colon, path = text.partition(":")
    # scp-like `[user@]host:path`: a colon before any slash. A Windows drive
    # (`C:\\...`) is one letter, and a local path has its slash first.
    if colon and "/" not in host and len(host) > 1:
        return f"{host.rpartition('@')[2].lower()}/{path.lstrip('/')}"
    return text


@git("config --get $key", ok=(0, 1))
def config_get(key: str) -> None:
    """One config value. Exit 1 means unset, not broken."""


@git("config --get-all $key", ok=(0, 1))
def config_all(key: str) -> None:
    """Every value of a key that repeats, such as remote.<name>.fetch."""


@git("config --type=bool --get $key", ok=(0, 1))
def config_bool(key: str) -> None:
    """A boolean key as true or false. Exit 1 means unset."""


@git("symbolic-ref --quiet $ref", ok=(0, 1, 128))
def symbolic_ref(ref: str) -> None:
    """What a symbolic ref points at."""


@git("symbolic-ref --quiet --short HEAD", ok=(0, 1, 128))
def current_branch() -> None:
    """The checked-out branch, short. Exit 1 on a detached HEAD."""


@git("show-ref --verify --quiet $ref", ok=(0, 1))
def ref_exists(ref: str) -> None:
    """Does this exact ref exist?"""


@git("for-each-ref --points-at=$ref --format=%(refname) refs/remotes/$remote/")
def remote_refs_at(ref: str, remote: str) -> None:
    """The remote-tracking refs at the commit this ref identifies."""


@git("for-each-ref --count=1 --contains $sha")
def refs_containing(sha: str) -> None:
    """One ref reaching this commit, or nothing."""


@git("rev-list --count $a..$b", ok=(0, 128))
def count_between(a: str, b: str) -> None:
    """How many commits b has that a does not."""


@git("rev-parse --show-toplevel", ok=(0, 128))
def toplevel() -> None:
    """The root of the worktree we stand in."""


@git("rev-parse --path-format=absolute --git-common-dir", ok=(0, 128))
def common_dir() -> None:
    """The repository directory every worktree of it shares."""


# --no-optional-locks is a git global, so it goes before the subcommand, which
# a spec shows and a tuple hides. Without it a listing writes another
# worktree's index and contends with a `git add` there.
#
# --ignored=matching lists the path an ignore pattern names: a directory the
# pattern matches is one entry, so node_modules/ is one line rather than forty
# thousand, and sub/gen/ stays sub/gen/ where traditional mode widens it to
# sub/. A directory no pattern names lists its ignored files. The recheck
# compares this listing; `ignored_groups` names it for people. It is also a strict
# superset of plain --porcelain, which is why there is one spec here and not
# two: asking twice was 18 of this program's 35 calls over nine worktrees.
# --untracked-files=normal overrides status.showUntrackedFiles=no, which hides
# untracked files and makes git reject --ignored outright. -z leaves each path
# unquoted, so check-ignore reads back exactly the path status named.
@git(
    "--no-optional-locks status --porcelain -z --untracked-files=normal "
    "--ignored=matching"
)
def status_entries() -> None:
    """Every change in a worktree, the gitignored paths included."""


# Exit 1 means none of the paths is ignored, which is an answer.
@git("check-ignore --verbose -z --stdin", ok=(0, 1))
def ignore_sources() -> None:
    """The ignore file, line and pattern behind each path read from stdin."""


# 128 is what git exits when it cannot reach the remote, and 1 when it
# refused to update a ref. Both are answers rather than failures: sync reads
# stderr to tell a moved tag from anything else, so it runs in the C locale.
# Asserted on what comes back, not on the code, because an ok= this wide would
# otherwise swallow a typo in one of the flags. --no-prune-tags overrides
# fetch.pruneTags, which would delete every local tag a remote lacks.
@git(
    "fetch --prune --tags --no-prune-tags $remote",
    ok=(0, 1, 128),
    mutates=True,
    env={"LC_ALL": "C"},
)
def fetch(remote: str) -> None:
    """Refresh a remote's tracking refs and every tag it has.

    Prunes only the tracking refs that are gone; local tags are never pruned.
    """


# Sync reads both network calls' results before it records a successful time.
@git("remote set-head $remote --auto", ok=(0, 128), mutates=True)
def set_head_auto(remote: str) -> None:
    """Ask the server which branch it serves by default."""


# --------------------------------------------------------------------------
# worktree records
# --------------------------------------------------------------------------


class Worktree:
    __slots__ = ("branch", "flags", "lock", "main", "path", "sha")

    path: str
    sha: str
    branch: str  # empty when detached or bare
    flags: frozenset[str]  # any of bare, detached, locked, prunable
    main: bool  # the original checkout, which git lists first
    lock: str  # the reason `git worktree lock --reason` gave, often empty

    def __init__(
        self,
        path: str,
        sha: str,
        branch: str,
        flags: frozenset[str],
        main: bool = False,
        lock: str = "",
    ) -> None:
        self.path = path
        self.sha = sha
        self.branch = branch
        self.flags = flags
        self.main = main
        self.lock = lock

    @property
    def label(self) -> str:
        """What a person calls it, and whether it is the one you can always
        go back to. Two branch names say nothing about which that is.

        The word appears once. A main checkout standing on a branch called
        main is `main`, not `main (main)`, and either way `main` finds it.
        """
        name = self.branch or "(detached)"
        return name if not self.main or name == "main" else f"{name} (main)"


def worktrees(repo: str | os.PathLike[str] | None = None) -> list[Worktree]:
    """Every worktree of this repository: the main checkout, then the rest
    oldest to newest, as `created_at` dates them. git's own order is the
    admin directories' names, which says nothing about when.

    `git worktree list --porcelain -z` NUL-terminates each attribute and ends
    a record with an empty one. Without -z git separates attributes by
    newline, so a directory name holding one parses into two worktrees,
    neither of which exists.
    """
    out = worktree_list(repo=repo).out
    found: list[Worktree] = []
    seen: set[str] = set()
    path = sha = branch = lock = ""
    flags: set[str] = set()

    def emit() -> None:
        nonlocal path, sha, branch, flags, lock
        if path:
            # The same directory under two spellings is still one worktree.
            key = str(Path(path).resolve())
            if key not in seen:
                seen.add(key)
                # git lists the main checkout first, and that ordering is the
                # only thing that says which one it is.
                main = not found
                found.append(Worktree(path, sha, branch, frozenset(flags), main, lock))
        path = sha = branch = lock = ""
        flags = set()

    for attr in out.split("\0"):
        if attr.startswith("worktree "):
            emit()
            path = attr[len("worktree ") :]
        elif attr.startswith("HEAD "):
            sha = attr[len("HEAD ") :]
        elif attr.startswith("branch "):
            branch = attr[len("branch ") :].removeprefix("refs/heads/")
        elif attr in ("bare", "detached"):
            flags.add(attr)
        elif attr == "locked" or attr.startswith("locked "):
            flags.add("locked")
            lock = attr[len("locked ") :]
        elif attr.startswith("prunable"):
            flags.add("prunable")
    emit()
    return sorted(found, key=created_at)


def created_at(wt: Worktree) -> float:
    """When `git worktree add` made it, read off its admin directory.

    git records no date, but `add` writes `commondir` into
    `.git/worktrees/<id>/` once and nothing rewrites it: `move` and `repair`
    touch `gitdir`, a checkout touches `HEAD` and `index`. The worktree's own
    `.git` file says which admin directory is its. The main checkout, and a
    worktree whose directory or admin record is gone, have no date and sort
    as 0 and infinity respectively.
    """
    if wt.main:
        return 0.0
    try:
        pointer = (
            (Path(wt.path) / ".git")
            .read_bytes()
            .decode("utf-8", "surrogateescape")
            .removesuffix("\n")
        )
        admin = Path(pointer.removeprefix("gitdir: "))
        if not admin.is_absolute():
            admin = Path(wt.path) / admin
        return (admin / "commondir").stat().st_mtime
    except OSError:
        return float("inf")


def main_worktree(repo: str | os.PathLike[str] | None = None) -> str:
    """The original checkout, which `worktrees` puts first."""
    records = worktrees(repo)
    return records[0].path if records else ""


# --------------------------------------------------------------------------
# refs
# --------------------------------------------------------------------------


def full_ref(name: str, repo: str | os.PathLike[str] | None = None) -> str:
    """The full ref naming branch `name`.

    A bare name used as a revision is resolved as a tag before a branch, so a
    tag called `origin/main` is what `origin/main` means to merge-base, cherry
    and ^{tree}. Point that tag at a commit containing an unmerged branch and
    the branch reads as merged: deleted, at exit 0, with nothing to say it
    happened.

    Remote-tracking first, because that is what a head branch normally is. A
    name with no remote-tracking ref is spelled under refs/heads/ whether or
    not it exists: a name resolving to nothing beats one resolving to a tag.
    """
    if not name:
        return ""
    if ref_exists(f"refs/remotes/{name}", repo=repo):
        return f"refs/remotes/{name}"
    return f"refs/heads/{name}"


def ref_name(ref: str) -> str:
    """The ref as a person says it."""
    return ref.removeprefix("refs/remotes/").removeprefix("refs/heads/")


# Answers that cannot change while one command runs, asked once per
# repository and directory: an assessment otherwise asks for the default
# remote fifteen times and the common directory nine.
_asked: dict[tuple[str, str | None, str], str] = {}


def _once(question: str, repo, answer) -> str:
    key = (question, os.fspath(repo) if repo is not None else None, os.getcwd())
    if key not in _asked:
        _asked[key] = answer()
    return _asked[key]


def shared_dir(repo: str | os.PathLike[str] | None = None) -> str:
    """The common directory, asked once."""
    return _once("common", repo, lambda: common_dir(repo=repo).value)


def remote(repo: str | os.PathLike[str] | None = None) -> str:
    """The configured default remote, or the sole remote when unset."""
    return _once("remote", repo, lambda: _default_remote(repo))


def _default_remote(repo: str | os.PathLike[str] | None) -> str:
    names = remotes(repo=repo).lines
    stated = config_get("checkout.defaultRemote", repo=repo).value
    if stated:
        return stated if stated in names else ""
    return names[0] if len(names) == 1 else ""


@git("rev-parse --verify $ref^{commit}", ok=(0, 128))
def local_sha(ref: str) -> None:
    """The commit a local ref identifies, or no answer."""


@git("$*config ls-remote --refs -- $remote $ref", ok=(0, 128))
def advertised_ref(remote: str, ref: str, config: tuple[str, ...] = ()) -> None:
    """Read the exact ref from a remote with a restricted fetch refspec."""


def advertised_object(
    remote: str,
    ref: str,
    repo: str | os.PathLike[str] | None = None,
    *,
    config: tuple[str, ...] = (),
) -> str:
    """The exact remote ref's object, without peeling annotated tags."""
    reply = advertised_ref(remote, ref, config, repo=repo)
    if not reply:
        raise Refused(f"could not verify {ref} on {remote}")
    if not reply.out:
        return ""
    sha, _, name = reply.value.partition("\t")
    if name != ref or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha):
        raise Refused(f"unexpected answer for {ref} on {remote}")
    return sha


@git(
    "fetch --no-tags --no-prune --no-write-fetch-head --refmap= -- $remote $sha",
    ok=(0, 1, 128),
    mutates=True,
)
def fetch_object(remote: str, sha: str) -> None:
    """Fetch an advertised commit without changing configured tracking refs."""


def fetched_tip(
    remote: str, branch: str, repo: str | os.PathLike[str] | None = None
) -> str:
    """The branch tip after a successful fetch, including a single-branch clone."""
    specs = config_all(f"remote.{remote}.fetch", repo=repo).lines
    if specs == [f"+refs/heads/*:refs/remotes/{remote}/*"]:
        return local_sha(f"refs/remotes/{remote}/{branch}", repo=repo).value
    ref = f"refs/heads/{branch}"
    sha = advertised_object(remote, ref, repo=repo)
    if not sha:
        return ""
    if not local_sha(sha, repo=repo).value and not fetch_object(remote, sha, repo=repo):
        raise Refused(f"could not fetch {branch} at {sha}")
    return sha


@git("log -1 --format=%ct $ref", ok=(0, 128))
def commit_date(ref: str) -> None:
    """The tip's committer date, in seconds since the epoch."""


@dataclass
class Head:
    ref: str | None
    source: str
    branch: str
    other: bool = False
    # The ref a remote HEAD resolves to, exactly as git named it.
    target: str | None = None

    def data(self) -> dict:
        """The ref the head resolves to: `refs/remotes/origin/main`, not
        `refs/remotes/origin/HEAD`, which every clone would report alike."""
        return {"ref": self.target or self.ref, "source": self.source}

    @property
    def unresolved(self) -> str:
        from . import sync

        return (
            "No main or master branch."
            if self.source == "inferred"
            else sync.hint("The head ref does not resolve")
        )


def head(repo: str | os.PathLike[str] | None = None) -> Head:
    """Resolve the remote HEAD locally, or infer main/master by committer date."""
    from . import sync

    remote_name = remote(repo)
    cache = sync.read(repo)
    remote_head = f"refs/remotes/{remote_name}/HEAD"
    target = symbolic_ref(remote_head, repo=repo).value if remote_name else ""
    plain = bool(remote_name and not target and ref_exists(remote_head, repo=repo))
    if plain:
        # A plain ref names no branch; one branch at its commit is the name.
        at = remote_refs_at(remote_head, remote_name, repo=repo).lines
        named = [ref for ref in at if ref != remote_head]
        target = named[0] if len(named) == 1 else ""
    if target or plain or (remote_name and cache["lastSync"]["refs"]):
        source = "remote" if cache["lastSync"]["refs"] else "clone"
        valid = target.startswith(f"refs/remotes/{remote_name}/") and bool(
            ref_exists(target, repo=repo)
        )
        branch = target.removeprefix(f"refs/remotes/{remote_name}/")
        if not valid:
            return Head(None, source, branch)
        return Head(remote_head, source, branch, target=target)
    found = [
        name
        for name in ("main", "master")
        if ref_exists(f"refs/heads/{name}", repo=repo)
    ]
    if not found:
        return Head(None, "inferred", "main")
    chosen = max(
        found,
        key=lambda name: int(
            commit_date(f"refs/heads/{name}", repo=repo).out.strip() or 0
        ),
    )
    return Head(f"refs/heads/{chosen}", "inferred", chosen, len(found) == 2)


# --------------------------------------------------------------------------
# per-worktree questions
# --------------------------------------------------------------------------


class Status:
    """What one `git status` says about a worktree.

    Both answers from one call. `changed` and `untracked` count what makes
    `git worktree remove` refuse; `ignored` is what it deletes at exit 0
    without --force and without a word, which nothing in git brings back
    because no ref ever pointed at them.
    """

    __slots__ = ("changed", "ignored", "untracked")

    changed: int
    untracked: int
    ignored: list[str]

    def __init__(self, changed: int, untracked: int, ignored: list[str]) -> None:
        self.changed = changed
        self.untracked = untracked
        self.ignored = ignored

    @property
    def dirty(self) -> bool:
        return bool(self.changed or self.untracked)


def status_of(path: str) -> Status:
    """Read a worktree once and answer both questions about it."""
    entries = iter(status_entries(repo=path).out.split("\0")[:-1])
    changed, untracked, ignored = 0, 0, []
    for entry in entries:
        if entry.startswith("!! "):
            ignored.append(entry[3:])
        elif entry.startswith("?? "):
            untracked += 1
        else:
            changed += 1
            if "R" in entry[:2] or "C" in entry[:2]:
                # A rename or copy names its source in a field of its own.
                next(entries, None)
    return Status(changed, untracked, ignored)


def ignored_paths(path: str) -> list[str]:
    """The gitignored paths alone, for a caller that has no verdict in hand."""
    return status_of(path).ignored


def ignored_groups(path: str, ignored: list[str]) -> list[str]:
    """The ignored paths as the ignore patterns name them, sorted by name.

    Each is the path git lists from the top level, a directory with a trailing
    slash, so `__pycache__` names src/pkg/__pycache__/ and never the tracked
    src/ above it. A pattern whose last part is a bare `*` or `**`, such as
    path/to/ignored/* or the `*` in cache/.gitignore, names a directory's
    contents, so its matches read as that directory. At the top level, which
    has no name to show, each match reads as itself.
    """
    if not ignored:
        return []
    out = ignore_sources(input="\0".join(ignored) + "\0", repo=path).out
    found = out.split("\0")[:-1]
    patterns = {
        name: pattern for _, _, pattern, name in zip(*[iter(found)] * 4, strict=True)
    }
    shown = set()
    for name in ignored:
        parent = os.path.dirname(name.rstrip("/"))
        last = patterns.get(name, "").rstrip("/").rpartition("/")[2]
        shown.add(f"{parent}/" if parent and last in ("*", "**") else name)
    return sorted(shown)
