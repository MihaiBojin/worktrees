"""The two holes in git that are the reason this exists, plus the two gates."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from worktrees import prune, verdicts
from worktrees import repo as R
from worktrees.git import GitError, Refused, guard

ROOT = Path(__file__).resolve().parents[1]

# --------------------------------------------------------------------------
# Hole 1: a squash merge inverts `git branch -d`
# --------------------------------------------------------------------------


def test_squashed_and_unmerged_are_indistinguishable_to_git(world) -> None:
    """The premise. Assert the shadow shadows before asserting the fix."""
    world.worktree("squashed")
    wt = world.parent / ".worktrees" / "squashed" / "repo"
    world.commit("feature.txt", "one\n", at=wt)
    world.worktree("unmerged")
    world.commit(
        "other.txt", "two\n", at=world.parent / ".worktrees" / "unmerged" / "repo"
    )

    # main takes squashed's change as one commit, which is what a forge does.
    (world.repo / "feature.txt").write_text("one\n")
    world.git("add", "--", "feature.txt")
    world.git("commit", "--quiet", "-m", "squash of squashed")

    for branch in ("squashed", "unmerged"):
        merged = world.git("branch", "--list", "--merged", "main", branch)
        assert merged == "", f"{branch} reads as merged and should not"
        ahead = world.git("rev-list", "--count", f"main..refs/heads/{branch}")
        assert ahead == "1", f"{branch} is {ahead} ahead, expected 1"

    # The checkout goes first, which is the order any reap uses; a branch in
    # use is refused for a reason that has nothing to do with merging.
    world.git("worktree", "remove", str(wt))
    proc = subprocess.run(
        ["git", "-C", str(world.repo), "branch", "-d", "squashed"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "not fully merged" in proc.stderr
    assert "-D" in proc.stderr, "git points you at the flag that deletes anything"


def test_the_probe_separates_them(world) -> None:
    world.worktree("squashed")
    world.commit(
        "feature.txt", "one\n", at=world.parent / ".worktrees" / "squashed" / "repo"
    )
    world.worktree("unmerged")
    world.commit(
        "other.txt", "two\n", at=world.parent / ".worktrees" / "unmerged" / "repo"
    )
    (world.repo / "feature.txt").write_text("one\n")
    world.git("add", "--", "feature.txt")
    world.git("commit", "--quiet", "-m", "squash of squashed")

    seen = {
        v.branch: v
        for v in verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")
    }
    assert seen["squashed"].verdict == verdicts.REMOVE
    assert seen["squashed"].proof == "squash"
    assert seen["unmerged"].verdict == verdicts.KEEP
    assert not seen["unmerged"].eligible


def test_a_branch_that_changed_nothing_is_empty(world) -> None:
    """Short-circuit: branch^{tree} == head^{tree}, whatever history says."""
    world.worktree("noop")
    seen = {
        v.branch: v
        for v in verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")
    }
    assert (seen["noop"].verdict, seen["noop"].reason) == (verdicts.KEEP, "unused")
    assert not seen["noop"].eligible


# --------------------------------------------------------------------------
# Hole 2: `git worktree remove` silently deletes ignored files
# --------------------------------------------------------------------------


def test_git_takes_ignored_files_without_a_word(world) -> None:
    """The premise, reproduced."""
    (world.repo / ".gitignore").write_text(".env\nnode_modules\n")
    world.git("add", "--", ".gitignore")
    world.git("commit", "--quiet", "-m", "ignore")
    wt = world.worktree("dirty")
    (wt / ".env").write_text("SECRET=1\n")
    (wt / "node_modules").mkdir()
    (wt / "node_modules" / "pkg.js").write_text("x\n")

    assert world.git("status", "--porcelain", at=wt) == ""
    proc = subprocess.run(
        ["git", "-C", str(world.repo), "worktree", "remove", str(wt)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert not wt.exists()


def test_ignored_files_are_listed_and_removed_with_the_worktree(world) -> None:
    (world.repo / ".gitignore").write_text(".env\nnode_modules\n")
    world.git("add", "--", ".gitignore")
    world.git("commit", "--quiet", "-m", "ignore")
    wt = world.merged_worktree("holds")
    (wt / ".env").write_text("SECRET=1\n")
    (wt / "node_modules").mkdir()
    (wt / "node_modules" / "pkg.js").write_text("x\n")

    v = {
        x.branch: x
        for x in verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")
    }["holds"]
    assert v.verdict == verdicts.REMOVE
    assert v.eligible
    assert v.ignored == 2

    from test_cli import run

    p = run(world, "gw remove", "holds", "--yes")
    assert p.returncode == 0, p.stderr
    assert "  delete ignored   .env, unrecoverable\n" in p.stderr
    assert "  delete ignored   node_modules/, unrecoverable\n" in p.stderr
    assert not wt.exists()


def test_ignored_directory_collapses_to_one_entry(world) -> None:
    """--ignored=matching, so node_modules/ is one line not forty thousand."""
    (world.repo / ".gitignore").write_text("node_modules\n")
    world.git("add", "--", ".gitignore")
    world.git("commit", "--quiet", "-m", "ignore")
    wt = world.worktree("big")
    (wt / "node_modules").mkdir()
    for i in range(20):
        (wt / "node_modules" / f"{i}.js").write_text("x\n")
    assert R.ignored_paths(str(wt)) == ["node_modules/"]


def test_ignored_paths_are_what_the_patterns_name(world) -> None:
    """Traditional mode would report `sub/` and `out/`: wider than any pattern,
    and one entry for files the patterns name one by one."""
    world.commit(".gitignore", "sub/gen/\n*.o\n")
    wt = world.worktree("built")
    (wt / "sub" / "gen" / "deep").mkdir(parents=True)
    (wt / "sub" / "gen" / "deep" / "c").write_text("x\n")
    (wt / "out").mkdir()
    for name in ("a.o", "b.o"):
        (wt / "out" / name).write_text("x\n")
    assert sorted(R.ignored_paths(str(wt))) == ["out/a.o", "out/b.o", "sub/gen/"]


def test_ignored_paths_read_as_the_gitignore_names_them(world) -> None:
    """A path the patterns match is shown whole, so a tracked directory above
    it never reads as ignored. A pattern for a directory's contents reads as
    that directory, and a pattern matching nothing reads as nothing."""
    world.commit(
        ".gitignore",
        "__pycache__\nnode_modules/\npath/to/ignored/*\n"
        "some-file-that-does-not-exist\nsome-file-that-exists\n",
    )
    (world.repo / "src" / "worktrees").mkdir(parents=True)
    world.commit("src/worktrees/a.py")
    wt = world.worktree("built")
    for name in (
        "src/worktrees/__pycache__/a.pyc",
        "node_modules/m.js",
        "some_subdirectory_with/node_modules/m.js",
        "path/to/ignored/one",
        "path/to/ignored/sub/two",
        "some-file-that-exists",
        "cache/.gitignore",
        "cache/data",
    ):
        (wt / name).parent.mkdir(parents=True, exist_ok=True)
        (wt / name).write_text("*\n")
    listed = R.ignored_paths(str(wt))
    assert R.ignored_groups(str(wt), listed) == [
        "cache/",
        "node_modules/",
        "path/to/ignored/",
        "some-file-that-exists",
        "some_subdirectory_with/node_modules/",
        "src/worktrees/__pycache__/",
    ]


def test_ignored_paths_read_from_every_ignore_file(world) -> None:
    """A nested .gitignore and .git/info/exclude name paths from the top level."""
    world.commit(".gitignore", "*.log\n**/node_modules\nsub/gen/\n")
    (world.repo / "packages" / "a").mkdir(parents=True)
    world.commit("packages/a/.gitignore", "dist/\n")
    with (world.repo / ".git" / "info" / "exclude").open("a") as exclude:
        exclude.write("secret\n")
    wt = world.worktree("built")
    for name in (
        "build/out/a.log",
        "build/out/b.log",
        "x.log",
        "packages/a/dist/js/app.js",
        "packages/a/node_modules/m.js",
        "sub/gen/deep/c",
        'we"ird dir/café.log',
        "secret",
    ):
        (wt / name).parent.mkdir(parents=True, exist_ok=True)
        (wt / name).write_text("x\n")
    listed = R.ignored_paths(str(wt))
    assert R.ignored_groups(str(wt), listed) == [
        "build/out/a.log",
        "build/out/b.log",
        "packages/a/dist/",
        "packages/a/node_modules/",
        "secret",
        "sub/gen/",
        'we"ird dir/café.log',
        "x.log",
    ]


def test_a_staged_rename_is_dirty_and_its_source_is_not_ignored(world) -> None:
    """With -z a rename carries its source as a field of its own."""
    world.commit("!! x")
    wt = world.worktree("renamed")
    world.git("mv", "!! x", "y", at=wt)
    status = R.status_of(str(wt))
    assert status.dirty
    assert status.ignored == []


def test_the_disclosure_and_the_count_use_the_listing(world) -> None:
    from test_cli import run

    world.commit(".gitignore", "*.log\n")
    wt = world.merged_worktree("logs")
    (wt / "build" / "out").mkdir(parents=True)
    for name in ("a.log", "b.log"):
        (wt / "build" / "out" / name).write_text("x\n")
    v = {
        x.branch: x
        for x in verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")
    }["logs"]
    assert v.eligible and v.ignored == 2
    # The paths are data before removal, so a caller can show them.
    preview = run(world, "gw prune", "--json")
    rows = {r["branch"]: r for r in json.loads(preview.stdout)["verdicts"]}
    assert (rows["logs"]["ignored"], rows["logs"]["ignoredPaths"]) == (
        2,
        ["build/out/a.log", "build/out/b.log"],
    )
    assert rows["main"]["ignoredPaths"] == []
    p = run(world, "gw prune", "--yes")
    assert p.returncode == 0, p.stderr
    assert p.stderr.count("  delete ignored   ") == 2
    assert "  delete ignored   build/out/a.log, unrecoverable\n" in p.stderr
    assert not wt.exists()


def test_the_disclosure_names_the_command_that_lists_every_ignored_file(
    world,
) -> None:
    """The disclosure names an ignored directory once; the command it prints
    lists every file in it, so a person can read them before answering."""
    import shlex

    from test_cli import run_on_a_terminal

    world.commit(".gitignore", "cache/\n")
    wt = world.merged_worktree("cached")
    (wt / "cache" / "deep").mkdir(parents=True)
    for name in ("a", "deep/b"):
        (wt / "cache" / name).write_text("x\n")
    code, out = run_on_a_terminal(world, "gw remove", "cached", answer="n\n")
    assert code == 0, out
    assert "  delete ignored   cache/, unrecoverable\n" in out
    lines = out.splitlines()
    at = next(
        i for i, ln in enumerate(lines) if ln.endswith("list every ignored file:")
    )
    # The command is the line under it, whole.
    command = shlex.split(lines[at + 1])
    assert command[:3] == ["git", "-C", str(wt)]
    listed = subprocess.run(command, capture_output=True, text=True, check=True)
    assert listed.stdout.splitlines() == ["cache/a", "cache/deep/b"]
    assert wt.exists()


def test_the_disclosure_escapes_what_would_not_print(world) -> None:
    """A newline would split the line and an escape would reach the terminal."""
    from test_cli import run

    world.commit(".gitignore", "*.log\n")
    wt = world.merged_worktree("odd")
    for name in ("a\x1b[31mb.log", "x\ny.log", "café.log"):
        (wt / name).write_text("x\n")
    p = run(world, "gw prune", "--yes")
    assert p.returncode == 0, p.stderr
    shown = [
        line.removeprefix("  delete ignored   ").removesuffix(", unrecoverable")
        for line in p.stderr.split("\n")
        if line.startswith("  delete ignored   ")
    ]
    assert sorted(shown) == ['"a\\033[31mb.log"', '"x\\ny.log"', "café.log"]
    assert "\x1b" not in p.stderr


# --------------------------------------------------------------------------
# Hole 1, the other half: deleting the branch the probe proved
# --------------------------------------------------------------------------


def test_a_branch_that_moved_since_the_verdict_is_not_deleted(world) -> None:
    """`update-ref -d` names the sha the ref must still hold, so a commit
    landing between the judgement and the removal fails the delete."""
    wt = world.worktree("squashed")
    world.commit("f.txt", "one\n", at=wt)
    (world.repo / "f.txt").write_text("one\n")
    world.git("add", "--", "f.txt")
    world.git("commit", "--quiet", "-m", "squash")

    v = {
        x.branch: x
        for x in verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")
    }["squashed"]
    assert v.verdict == verdicts.REMOVE

    after = world.commit("late.txt", "late\n", at=wt)
    assert after != v.sha
    with pytest.raises(GitError):
        prune.ref_delete("refs/heads/squashed", v.sha, repo=world.repo)
    assert world.git("rev-parse", "refs/heads/squashed") == after


# --------------------------------------------------------------------------
# Gate 1: a ref naming a branch resolves to that branch
# --------------------------------------------------------------------------


def test_a_tag_cannot_answer_for_a_branch(world) -> None:
    """A1/A7. gitrevisions resolves a bare name as a tag before a branch."""
    world.worktree("feature")
    world.commit("f.txt", "f\n", at=world.parent / ".worktrees" / "feature" / "repo")
    # A tag with the branch's name, on a commit main already contains.
    world.git("tag", "feature", "main")

    v = {
        x.branch: x
        for x in verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")
    }["feature"]
    assert v.verdict != verdicts.REMOVE, "the tag answered for the branch"


def test_the_head_ref_is_never_a_bare_name(world) -> None:
    """A3. The prefix is needed on the head ref as well as on the branch."""
    world.git("tag", "main", "main")
    assert R.full_ref("main") == "refs/heads/main"
    world.git("update-ref", "refs/remotes/origin/main", "main")
    assert R.full_ref("origin/main") == "refs/remotes/origin/main"


def test_every_printed_sha_is_a_commit(world) -> None:
    """A2. An annotated tag's sha gives a restore line with an empty tree."""
    world.worktree("done")
    sha = world.git("rev-parse", "refs/heads/done")
    line = prune.restore_line("done")
    assert line == f"git branch done {sha}"
    assert world.git("cat-file", "-t", sha) == "commit"
    assert prune.restore_line("no-such-branch") == ""


# git rejects a space and a control character in a branch name, and permits
# `$`, a backtick, `;` and `>`. Unquoted, this one redirects: the shell writes
# `pwned` and passes git a branch called `weird`.
HOSTILE = "weird>pwned"


def test_the_restore_line_is_safe_to_paste(world) -> None:
    """The other half of A2. The line exists to be pasted into a shell."""
    world.git("branch", HOSTILE, "main")
    sha = world.git("rev-parse", f"refs/heads/{HOSTILE}")
    line = prune.restore_line(HOSTILE)
    assert line == f"git branch '{HOSTILE}' {sha}"

    world.git("branch", "--delete", "--force", HOSTILE)
    subprocess.run(["bash", "-c", line], cwd=world.repo, check=True)
    assert world.git("rev-parse", f"refs/heads/{HOSTILE}") == sha
    assert not (world.repo / "pwned").exists()


def test_the_switch_hint_is_safe_to_paste(world) -> None:
    """`gwbc` refusing a name it already has prints the same kind of line,
    built from a name somebody typed."""
    from worktrees import new_branch

    world.git("branch", HOSTILE, "main")
    with pytest.raises(new_branch.Refusal) as caught:
        new_branch.create(HOSTILE)
    hint = str(caught.value).split("; ", 1)[1]
    assert hint == f"git switch '{HOSTILE}' checks it out"


# --------------------------------------------------------------------------
# Gate 2: the head branch survives whatever the verdict says
# --------------------------------------------------------------------------


def test_the_head_branch_is_never_proposed(world) -> None:
    """B1. A head branch checked out in a linked worktree."""
    path = world.parent / ".worktrees" / "main-again" / "repo"
    path.parent.mkdir(parents=True)
    world.git("worktree", "add", "--quiet", "--detach", str(path), "main")
    world.git("checkout", "--quiet", "-B", "second", "main", at=path)

    # A worktree on the head branch itself, made the way git allows.
    world.git("worktree", "add", "--quiet", "--detach", str(path.parent / "x"), "main")

    rows = verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")
    assert all(v.branch != "main" for v in rows)


def test_a_tag_shadowing_the_head_branch_does_not_shadow_it(world) -> None:
    """B2. `git tag origin/main feature` is the spelling that makes it visible."""
    world.worktree("feature")
    world.commit("f.txt", "f\n", at=world.parent / ".worktrees" / "feature" / "repo")
    world.git("update-ref", "refs/remotes/origin/main", "main")
    world.git("tag", "origin/main", "refs/heads/feature")

    assert R.full_ref("origin/main") == "refs/remotes/origin/main"
    v = {
        x.branch: x
        for x in verdicts.assess(R.worktrees(), "", R.full_ref("origin/main"), "main")
    }
    assert v["feature"].verdict != verdicts.REMOVE


def test_a_detached_worktree_is_named_not_mistaken(world) -> None:
    """B7."""
    path = world.parent / ".worktrees" / "detached" / "repo"
    path.parent.mkdir(parents=True)
    world.git("worktree", "add", "--quiet", "--detach", str(path), "main")
    v = verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")
    assert len(v) == 1
    assert v[0].branch == ""
    assert v[0].label == "(detached)"
    assert (v[0].verdict, v[0].reason) == (verdicts.KEEP, "unused")
    assert not v[0].eligible


# --------------------------------------------------------------------------
# the guard
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ("reset", "--hard", "HEAD"),
        ("clean", "-f"),
        ("clean", "-fdx"),
        ("clean", "--force"),
        ("push", "--force", "origin", "main"),
        ("push", "-f", "origin", "main"),
        ("worktree", "remove", "--force", "/tmp/x"),
        ("worktree", "remove", "-f", "/tmp/x"),
        ("branch", "-D", "x"),
        ("branch", "--delete", "--force", "x"),
        ("branch", "-d", "-f", "x"),
        ("branch", "-df", "x"),
        ("branch", "-fd", "x"),
        ("branch", "--delete", "-f", "x"),
        ("branch", "-d", "--force", "x"),
        ("branch", "-rD", "x"),
        ("push", "origin", "+refs/heads/a:refs/heads/a"),
        ("push", "--force-with-lease", "origin", "+a:a"),
        ("fetch", "origin", "+refs/heads/main:refs/heads/main"),
        ("fetch", "origin", "+main:main"),
        ("fetch", "--force", "origin", "main:main"),
        ("fetch", "-f", "origin", "refs/heads/*:refs/heads/*"),
        ("fetch", "origin", "+refs/tags/*:refs/tags/*"),
        ("fetch", "--force", "origin", "tag", "v1"),
        ("update-ref", "-d", "refs/heads/x"),
        ("update-ref", "-d", "refs/heads/x", ""),
        ("update-ref", "-d", "refs/heads/x", "HEAD"),
        ("update-ref", "-d", "refs/heads/x", "main"),
        ("update-ref", "-d", "refs/heads/x", "0e68734"),
        ("update-ref", "-d", "refs/heads/x", "f" * 40, "extra"),
        ("update-ref", "--stdin"),
    ],
)
@pytest.mark.parametrize("config", [(), ("-c", "remote.origin.mirror=false")])
def test_the_guard_refuses(argv, config) -> None:
    with pytest.raises(Refused):
        guard((*config, *argv))


def test_a_forced_fetch_refspec_takes_a_local_branch(world) -> None:
    """The premise behind the fetch rule, reproduced: `+SRC:DST` moves a
    local branch to the remote's commit at exit 0, and the commit only that
    branch reached is gone from every ref."""
    bare = world.root / "upstream.git"
    world.git("init", "--quiet", "--bare", str(bare))
    world.git("push", "--quiet", str(bare), "main")
    world.git("switch", "--quiet", "--create", "work")
    mine = world.commit("mine.txt")
    world.git("switch", "--quiet", "main")
    world.git("fetch", "--quiet", str(bare), "+main:work")
    held = world.git("for-each-ref", "--contains", mine, "--format=%(refname)")
    assert held == "", "git kept the commit, so this premise is stale"

    with pytest.raises(Refused):
        guard(["fetch", str(bare), "+main:work"])


def test_git_reads_an_empty_old_value_as_no_old_value(world) -> None:
    """The premise behind the sha check, reproduced.

    `update-ref -d <ref> ""` is not a compare-and-delete that fails. git
    takes the branch at exit 0, whatever it pointed at, so a guard counting
    arguments rather than reading the last one passes `branch -D`.
    """
    world.git("branch", "victim", "main")
    subprocess.run(
        ["git", "-C", str(world.repo), "update-ref", "-d", "refs/heads/victim", ""],
        capture_output=True,
        text=True,
        check=True,
    )
    gone = subprocess.run(
        ["git", "-C", str(world.repo), "rev-parse", "--verify", "refs/heads/victim"],
        capture_output=True,
        text=True,
    )
    assert gone.returncode != 0, "git kept the branch, so this premise is stale"

    with pytest.raises(Refused):
        guard(["update-ref", "-d", "refs/heads/victim", ""])


@pytest.mark.parametrize(
    "argv",
    [
        ("push", "--force-with-lease", "origin", "main"),
        ("worktree", "remove", "--", "/tmp/x"),
        ("branch", "-d", "--", "x"),
        ("branch", "-f", "x", "main"),
        ("fetch", "--prune", "--tags", "--no-prune-tags", "origin"),
        ("fetch", "origin", "+refs/heads/*:refs/remotes/origin/*"),
        ("fetch", "--force", "origin", "main:refs/remotes/origin/main"),
        ("fetch", "origin", "main:main"),
        ("fetch", "git@github.com:owner/repo.git", "main"),
        ("fetch", "origin", "tag", "v1"),
        ("update-ref", "-d", "refs/heads/x", "0" * 40),
        ("update-ref", "-d", "refs/heads/x", "a" * 64),
        ("clean", "-n"),
        ("status", "--porcelain"),
    ],
)
def test_the_guard_allows(argv) -> None:
    guard(argv)


def test_the_guard_cannot_be_bypassed(world) -> None:
    """It runs on the resolved argv inside the wrapper, not at declaration."""
    from worktrees.git import git

    @git("branch $flag x")
    def sneaky(flag: str) -> None:
        """A caller assembling a refused command from data."""

    with pytest.raises(Refused):
        sneaky("-D")


def test_a_spec_naming_an_unknown_parameter_fails_at_import(world) -> None:
    """A typo in a spec is cheapest to hear about at decoration."""
    from worktrees.git import git

    with pytest.raises(NameError, match=r"\$brnch"):

        @git("branch -d $brnch")
        def typo(branch: str) -> None:
            """The spec and the signature disagree."""


def test_the_spec_must_be_a_string(world) -> None:
    """The bare `@git` form is gone; say so rather than failing in shlex."""
    from worktrees.git import git

    with pytest.raises(TypeError, match="takes the command as a string"):

        @git  # type: ignore[arg-type]
        def bare(ref: str) -> None:
            """Decorated the old way."""


def test_no_unexpected_git_command_ran(world) -> None:
    """The registry is the whole surface; a run stays inside it."""
    from worktrees.git import commands, options

    world.merged_worktree("done")
    verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")

    # The canary. An empty log is indistinguishable from a run that never
    # reached git, and would pass every assertion below. Named commands
    # rather than a count, so dropping a redundant call does not fail here.
    for flag in ("--ignored=matching", "--is-ancestor"):
        assert any(flag in argv for argv in options.log), options.log

    def subcommand(argv: tuple[str, ...]) -> str:
        rest = list(argv[1:])
        if rest[:1] == ["-C"]:
            del rest[:2]
        # --version is Git's standalone metadata query.
        while rest and rest[0].startswith("--") and rest[0] != "--version":
            del rest[0]
        return rest[0]

    declared = {subcommand(("git", *c.shape)) for c in commands()}
    for argv in options.log:
        assert subcommand(argv) in declared, f"unregistered: {' '.join(argv)}"


# --------------------------------------------------------------------------
# one git status per worktree, not two
# --------------------------------------------------------------------------


def test_a_worktree_is_read_once(world) -> None:
    """`--ignored=matching` is a superset of plain `--porcelain`, so asking
    both ways was half of every assessment's git calls.
    """
    from worktrees.git import options

    for name in ("a", "b", "c"):
        world.worktree(name)
    verdicts.assess(R.worktrees(), "", "refs/heads/main", "main")

    status = [argv for argv in options.log if "--ignored=matching" in argv]
    assert len(status) == 3, status
    assert all("--ignored=matching" in argv for argv in status)


def test_the_guard_names_every_rule_it_enforces(world) -> None:
    """The footer --explain prints is generated, so it cannot fall behind."""
    from worktrees.git import RULES

    assert len(RULES) == 8
    for rule in RULES:
        assert rule.named
        assert rule.why
    # Each one refuses something, and says so in its own words.
    assert "update-ref" in "".join(rule.refusal("update-ref") for rule in RULES)


def test_the_readme_names_every_rule(world) -> None:
    """README.md is the third copy of the list. `--explain` generates its
    copy from the rules; this one is written out, so it is diffed instead.
    """
    from worktrees.git import RULES

    block = ROOT.joinpath("README.md").read_text().split("## What it refuses")[1]
    listed = " ".join(block.split("```")[1].split())
    for rule in RULES:
        assert rule.named in listed, rule.named
