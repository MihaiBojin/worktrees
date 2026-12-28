"""Assessment keeps evidence separate from deletion protections."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import argv, env_for
from test_cli import run


def rows(world, entry="gw prune", *flags, at=None) -> list[dict]:
    result = run(world, entry, "--json", *flags, at=at)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["verdicts"]


def finished(world, name="done") -> Path:
    wt = world.worktree(name)
    world.commit("finished", at=wt)
    world.git("merge", "--quiet", "--no-ff", "-m", "merge", name)
    return wt


@pytest.mark.parametrize(
    "history",
    [
        "new",
        "old",
        "fast-forward",
        "merge",
        "squash",
        "content",
        "unfinished",
        "unrelated",
    ],
)
def test_worktree_and_loose_branch_share_proof(world, history):
    world.git("branch", "feature")
    if history == "old":
        world.commit("later")
    elif history != "new":
        world.git("switch", "--quiet", "feature")
        if history == "unrelated":
            world.git("checkout", "--orphan", "other")
            world.commit("README", "unrelated")
            world.git("branch", "-f", "feature", "other")
        else:
            world.commit("feature")
        world.git("switch", "--quiet", "main")
        if history in ("fast-forward", "merge"):
            world.git(
                "merge",
                "--quiet",
                "--ff-only" if history == "fast-forward" else "--no-ff",
                "-m",
                "merged",
                "feature",
            )
        elif history in ("squash", "content"):
            world.git("merge", "--quiet", "--squash", "feature")
            world.git("commit", "--quiet", "-m", "squashed change")
            if history == "content":
                world.commit("unrelated")
    # A branch whose tip is on the head's first-parent history reads as used
    # when its reflog records a commit made on it, as unused otherwise.
    want, reason = {
        "new": ("keep", "unused"),
        "old": ("keep", "unused"),
        "fast-forward": ("remove", "merged"),
        "merge": ("remove", "merged"),
        "squash": ("remove", "merged"),
        "content": ("remove", "merged"),
        "unfinished": ("keep", "unpushed"),
        "unrelated": ("keep", "unknown"),
    }[history]
    loose = {r["branch"]: r for r in rows(world, "gw branch status")}["feature"]
    wt = world.parent / ".worktrees" / "feature" / "repo"
    wt.parent.mkdir(parents=True)
    world.git("worktree", "add", "--quiet", str(wt), "feature")
    attached = {r["branch"]: r for r in rows(world)}["feature"]
    assert loose["verdict"] == attached["verdict"] == want
    assert loose["reason"] == attached["reason"] == reason
    assert loose["proof"] == attached["proof"]
    assert loose["sha"] == attached["sha"]
    assert loose["eligible"] == attached["eligible"] == (want == "remove")
    assert "feature" not in {r["branch"] for r in rows(world, "gw branch status")}


def test_divergent_local_main_is_not_the_assessed_first_parent_history(world):
    base = world.git("rev-parse", "main")
    world.git("remote", "add", "origin", "https://example.test/repo.git")
    world.git("update-ref", "refs/remotes/origin/trunk", base)
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    world.commit("local")
    world.worktree("feature")
    row = {r["branch"]: r for r in rows(world)}["feature"]
    assert row["verdict"] == "keep"
    assert not row["eligible"]


@pytest.mark.parametrize("detached", [False, True])
@pytest.mark.parametrize("protection", ["locked", "tracked", "untracked", "current"])
def test_a_checkout_fact_decides_a_finished_worktree(world, protection, detached):
    """The checkout fact is the reason, and the branch's proof stays beside it."""
    wt = finished(world)
    if detached:
        world.git("checkout", "--quiet", "--detach", at=wt)
    if protection == "locked":
        world.git("worktree", "lock", str(wt))
    elif protection == "tracked":
        (wt / "README").write_text("changed")
    elif protection == "untracked":
        (wt / "untracked").write_text("keep")
    result = rows(world, at=wt if protection == "current" else None)
    row = next(r for r in result if r["path"] == str(wt))
    dirty = protection in ("tracked", "untracked")
    assert row["verdict"] == "keep"
    assert row["reason"] == ("uncommitted" if dirty else protection)
    if dirty:
        assert (
            row["why"]
            == {
                "tracked": "it has uncommitted changes to 1 file",
                "untracked": "it has 1 untracked path",
            }[protection]
        )
    assert row["proof"]
    assert not row["eligible"]
    assert row["protections"]
    assert wt.exists()


@pytest.mark.parametrize("detached", [False, True])
def test_initialized_submodule_blocks_finished_worktree(world, detached):
    module = world.root / "module"
    world.git("init", "--quiet", "-b", "main", str(module))
    world.commit("README", at=module)
    wt = world.worktree("done")
    world.git(
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "--quiet",
        str(module),
        "module",
        at=wt,
    )
    world.git("commit", "--quiet", "-m", "module", at=wt)
    world.git("merge", "--quiet", "--no-ff", "-m", "merge", "done")
    if detached:
        world.git("checkout", "--quiet", "--detach", at=wt)
    row = next(r for r in rows(world) if r["path"] == str(wt))
    assert (row["verdict"], row["reason"]) == ("keep", "submodule")
    assert not row["eligible"]
    assert "git submodule deinit --all" in row["why"]
    assert (wt / "module" / "README").exists()


def test_a_submodule_store_left_by_deinit_blocks_removal_until_deleted(world):
    """`git worktree remove` refuses while the store exists, so gwp must too."""
    module = world.root / "module"
    world.git("init", "--quiet", "-b", "main", str(module))
    world.commit("README", at=module)
    wt = world.worktree("done")
    world.git(
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "--quiet",
        str(module),
        "module",
        at=wt,
    )
    world.git("commit", "--quiet", "-m", "module", at=wt)
    world.git("merge", "--quiet", "--no-ff", "-m", "merge", "done")
    world.git("submodule", "deinit", "--quiet", "--all", "--force", at=wt)
    store = world.git(
        "rev-parse", "--path-format=absolute", "--git-path", "modules", at=wt
    )
    row = next(r for r in rows(world) if r["path"] == str(wt))
    assert not row["eligible"]
    assert f"then delete {store}" in row["why"]
    shutil.rmtree(store)
    result = run(world, "gw prune", "--yes")
    assert result.returncode == 0, result.stderr
    assert not wt.exists()


def test_a_submodule_kept_after_its_gitmodules_went_still_blocks_removal(world):
    """The store outlives `.gitmodules`, so the check still runs without it."""
    module = world.root / "module"
    world.git("init", "--quiet", "-b", "main", str(module))
    world.commit("README", at=module)
    wt = world.worktree("done")
    world.git(
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "--quiet",
        str(module),
        "module",
        at=wt,
    )
    world.git("commit", "--quiet", "-m", "module", at=wt)
    world.git("rm", "--quiet", ".gitmodules", at=wt)
    world.git("commit", "--quiet", "-m", "no gitmodules", at=wt)
    world.git("merge", "--quiet", "--no-ff", "-m", "merge", "done")
    assert not (wt / ".gitmodules").exists()
    row = next(r for r in rows(world) if r["path"] == str(wt))
    assert (row["verdict"], row["reason"]) == ("keep", "submodule")
    assert not row["eligible"]
    assert (wt / "module" / "README").exists()


def test_a_worktree_that_cannot_hold_a_submodule_is_not_asked_about_one(world):
    """`git submodule status` is the costliest check, and answers nothing here."""
    world.merged_worktree("done")
    result = run(world, "gw prune", "--json", "-v")
    assert result.returncode == 0, result.stderr
    assert "--git-dir --git-path modules" in result.stderr
    assert "submodule status" not in result.stderr


def test_a_locked_worktree_whose_directory_is_away_is_kept_and_assessed(world):
    away = world.worktree("away")
    world.git("worktree", "lock", str(away))
    away.rename(away.with_name("elsewhere"))
    done = world.merged_worktree("done")
    found = {r["branch"]: r for r in rows(world)}
    assert (found["away"]["verdict"], found["away"]["reason"]) == ("keep", "locked")
    assert not found["away"]["eligible"]
    assert found["away"]["protections"][0].startswith("it is locked; ")
    assert "its directory is missing" in found["away"]["protections"]
    assert found["done"]["eligible"]
    result = run(world, "gw prune", "--yes")
    assert result.returncode == 0, result.stderr
    assert not done.exists()
    assert "branch refs/heads/away\nlocked" in world.git(
        "worktree", "list", "--porcelain"
    )


@pytest.mark.parametrize("name", ["main", "master", "trunk"])
def test_protected_branch_names_with_nonconventional_remote_head(world, name):
    world.git("branch", "master")
    world.git("branch", "trunk")
    world.git("switch", "--quiet", "-c", "holding")
    world.git("remote", "add", "origin", "https://example.test/repo.git")
    world.git("update-ref", "refs/remotes/origin/trunk", "trunk")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    loose = {r["branch"]: r for r in rows(world, "gw branch status")}[name]
    assert (loose["verdict"], loose["reason"]) == ("keep", "protected")
    assert not loose["eligible"]
    assert "branch" in loose["why"]
    wt = world.root / f"protected-{name}"
    world.git("worktree", "add", "--quiet", str(wt), name)
    row = next(r for r in rows(world) if r["path"] == str(wt))
    assert not row["eligible"]
    assert "branch" in row["why"]


@pytest.mark.parametrize("message", [False, True])
@pytest.mark.parametrize("change", ["none", "rename", "rebase", "detach"])
def test_stash_ownership_requires_subject_and_first_parent(
    world, monkeypatch, message, change
):
    wt = finished(world)
    if change == "detach":
        world.git("checkout", "--quiet", "--detach", at=wt)
    (wt / "README").write_text("stash this")
    world.git("stash", "push", *(["-m", "saved"] if message else []), at=wt)
    stash = world.git("rev-parse", "refs/stash")
    if change == "rename":
        world.git("branch", "-m", "done", "renamed")
    elif change == "rebase":
        monkeypatch.setenv("GIT_COMMITTER_DATE", "@1700000100 +0000")
        world.git(
            "rebase",
            "--quiet",
            "--force-rebase",
            "--onto",
            "main~1",
            "main~1",
            "done",
            at=wt,
        )
    row = next(r for r in rows(world) if r["path"] == str(wt))
    assert row["stashes"] == ([stash] if change == "none" else [])
    if change == "none":
        assert row["verdict"] == "remove"
        assert not row["eligible"]
        assert "stash" in row["why"]


@pytest.mark.parametrize("message", [False, True])
def test_prefix_sharing_branches_have_distinct_stashes(world, message):
    paths = {name: world.worktree(name) for name in ("topic", "topic-more")}
    shas = {}
    for name, path in paths.items():
        (path / "README").write_text(name)
        world.git(
            "stash",
            "push",
            *(["-m", "saved 'quoted'; $(data)"] if message else []),
            at=path,
        )
        shas[name] = world.git("rev-parse", "refs/stash")
    attached = {r["branch"]: r for r in rows(world)}
    for name, path in paths.items():
        assert attached[name]["stashes"] == [shas[name]]
        world.git("worktree", "remove", str(path))
    loose = {r["branch"]: r for r in rows(world, "gw branch status")}
    for name in paths:
        assert loose[name]["stashes"] == [shas[name]]


def snapshot(path: Path) -> dict[str, bytes]:
    """Every file under `path`, but the proofs an assessment saves for the
    next one: a cache of facts about commits, and no part of the repository."""
    return {
        str(p.relative_to(path)): p.read_bytes()
        for p in path.rglob("*")
        if p.is_file() and p.name != "git-worktrees-proofs.json"
    }


@pytest.mark.parametrize(
    "entry,flags",
    [
        ("gw prune", ()),
        ("gw prune", ("--table",)),
        ("gw", ("prune",)),
        ("gw", ("prune", "--table")),
    ],
)
def test_preview_preserves_repository_files_refs_stashes_and_stale_records(
    world, entry, flags
):
    world.commit(".gitignore", ".env\n")
    wt = finished(world)
    (wt / ".env").write_text("secret")
    (wt / "README").write_text("saved")
    world.git("stash", "push", "-m", "saved", at=wt)
    stale = world.worktree("gone")
    shutil.rmtree(stale)
    # A divergent branch reaches the synthetic squash probe.
    pending = world.worktree("pending")
    world.commit("pending", at=pending)
    cache = world.repo / ".git" / "git-worktrees-sync.json"
    cache.write_text('{"sentinel": true}\n')
    before = snapshot(world.repo)
    ignored = (wt / ".env").read_bytes()
    records = world.git("worktree", "list", "--porcelain")
    refs = world.git("show-ref")
    stashes = world.git("stash", "list", "--format=%H")
    result = run(world, entry, *flags, "--json")
    assert result.returncode == 0, result.stderr
    assert snapshot(world.repo) == before
    assert world.git("worktree", "list", "--porcelain") == records
    assert world.git("show-ref") == refs
    assert world.git("stash", "list", "--format=%H") == stashes
    assert (wt / ".env").read_bytes() == ignored
    assert str(stale) in json.loads(result.stdout)["stale"]


def test_keep_filter_preserves_ineligible_kept_rows(world):
    world.worktree("empty")
    finished(world)
    result = rows(world, "gw prune", "--only", "keep")
    assert {r["branch"]: r["reason"] for r in result} == {
        "main": "main-checkout",
        "empty": "unused",
    }
    assert all(r["verdict"] == "keep" and not r["eligible"] for r in result)


@pytest.mark.parametrize("detached", [False, True])
@pytest.mark.parametrize("permission", [False, True])
def test_empty_permission_sets_the_table_verdict_and_filter(
    world, detached, permission
):
    path = world.worktree("empty")
    if detached:
        world.git("checkout", "--quiet", "--detach", at=path)
    locked = world.worktree("locked")
    world.git("worktree", "lock", str(locked))
    flags = ["--delete", "empty", "--delete", "reflog"] if permission else []
    result = run(world, "gw prune", *flags, "--table")
    assert result.returncode == 0, result.stderr
    label = "(detached)" if detached else "empty"
    line = next(line for line in result.stdout.splitlines() if label in line)
    cells = [cell.strip() for cell in line.split("|")[1:-1]]
    assert cells == [
        label,
        "remove" if permission else "keep",
        "unused",
        "yes" if permission else "no",
    ]
    removable = rows(world, "gw prune", *flags, "--only", "remove")
    assert [r["path"] for r in removable] == ([str(path)] if permission else [])
    kept = rows(world, "gw prune", *flags, "--only", "keep")
    assert {r["branch"] for r in kept} == (
        {"main", "locked"}
        if permission
        else {"main", "locked", "" if detached else "empty"}
    )
    assert path.exists() and locked.exists()


@pytest.mark.parametrize(
    "args",
    [
        ("prune", "done"),
        ("prune", "--branch", "done"),
    ],
)
def test_retired_status_and_prune_targets_are_usage_errors(world, args):
    wt = finished(world)
    result = run(world, "gw", *args)
    assert result.returncode == 2, result.stderr
    assert wt.exists()


@pytest.mark.parametrize("name", ["status", "s", "st"])
def test_retired_status_names_are_usage_errors_that_point_at_list(world, name):
    target = world.worktree(name)
    result = run(world, "gw", name)
    assert result.returncode == 2
    assert f"gw list {name}" in result.stderr
    result = run(world, "gw", "list", name)
    assert result.returncode == 0, result.stderr
    assert "WORKTREE" in result.stdout and str(target.resolve()) in result.stdout
    assert target.is_dir()


def test_first_parent_history_is_read_once_per_assessment(world):
    from worktrees import cli
    from worktrees.git import options

    for name in ("one", "two", "three"):
        world.worktree(name)
    assert cli.gw(["prune", "--json"]) == 0
    calls = [argv for argv in options.log if "--first-parent" in argv]
    assert len(calls) == 1, calls


def test_validated_forge_precedes_fast_forward_empty(world, network):
    from test_branch_forge import evidence, stub
    from test_branches import cli, local_branch

    local_branch(world)
    world.git("merge", "--quiet", "--ff-only", "feature")
    world.git("remote", "add", "origin", "git@github.com:owner/repo.git")
    world.git("update-ref", "refs/remotes/origin/main", "main")
    env = stub(world, "github", [evidence(world, "github")], network)
    loose = cli(world, "branch", "status", "feature", "--json", env=env)
    assert loose.returncode == 0, loose.stderr
    row = json.loads(loose.stdout)["verdicts"][0]
    assert row["verdict"] == "remove"
    assert row["proof"] == "forge"
    wt = world.root / "feature"
    world.git("worktree", "add", "--quiet", str(wt), "feature")
    preview = cli(world, "prune", "--json", env=env)
    assert preview.returncode == 0, preview.stderr
    attached = next(
        r for r in json.loads(preview.stdout)["verdicts"] if r["branch"] == "feature"
    )
    assert attached["verdict"] == "remove"
    assert attached["proof"] == "forge"
    assert attached["eligible"]


def test_historical_combined_squash_proof_survives_later_head_edit(world):
    from worktrees import merged

    wt = world.worktree("feature")
    world.commit("feature", "first\n", at=wt)
    world.commit("feature", "second\n", at=wt)
    world.git("merge", "--quiet", "--squash", "feature")
    world.git("commit", "--quiet", "-m", "squash")
    world.commit("feature", "later upstream edit\n")
    assert merged.squash_matches("refs/heads/feature", "refs/heads/main")


@pytest.mark.parametrize(
    ("below", "unfinished", "want"),
    [
        (1, False, ("remove", "merged")),
        (2, False, ("remove", "merged")),
        (1, True, ("keep", "unpushed")),
    ],
)
def test_stack_squashed_one_request_at_a_time_is_merged(world, below, unfinished, want):
    # Each request of a stack lands as its own squash, and the top branch is
    # never rebased here, so its commits still carry every branch below it.
    base = "main"
    for level in range(below):
        wt = world.worktree(f"below-{level}", base)
        world.commit(f"below-{level}", "below\n", at=wt)
        base = f"below-{level}"
    top = world.worktree("top", base)
    world.commit("top", "first\n", at=top)
    world.commit("top", "second\n", at=top)
    for branch in [f"below-{level}" for level in range(below)] + ["top"]:
        world.git("merge", "--quiet", "--squash", branch)
        world.git("commit", "--quiet", "-m", f"squash {branch}")
    world.commit("top", "later upstream edit\n")
    if unfinished:
        world.commit("unfinished", at=top)
    row = next(r for r in rows(world) if r["branch"] == "top")
    assert (row["verdict"], row["reason"]) == want
    assert row["proof"] == ("" if unfinished else "squash")


def test_git_wrapper_standard_input_is_data(world):
    from worktrees.git import git

    @git("hash-object --stdin")
    def hash_input():
        """Hash data without storing an object."""

    value = "$(touch should-not-exist)\n"
    import subprocess

    expected = subprocess.run(
        ["git", "hash-object", "--stdin"],
        input=value,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    assert hash_input(input=value).out == expected
    assert not (world.repo / "should-not-exist").exists()


@pytest.mark.parametrize("setting", ["diff.context", "environment"])
def test_squash_patch_identity_keeps_surrounding_context(world, monkeypatch, setting):
    from worktrees import merged

    world.commit("file", "a\nb\nc\nold\nd\ne\n")
    wt = world.worktree("feature")
    world.commit("file", "a\nb\nc\nnew\nd\ne\n", at=wt)
    world.commit("file", "x\nb\nc\nold\nd\ne\n")
    world.commit("file", "x\nb\nc\nnew\nd\ne\n")
    if setting == "environment":
        monkeypatch.setenv("GIT_DIFF_OPTS", "--unified=0")
    else:
        world.git("config", setting, "0")
    assert not merged.squash_matches("refs/heads/feature", "refs/heads/main")


def _patch_id(world, mode: str, base: str, tip: str) -> str:
    patch = world.git("diff", base, tip) + "\n"
    return subprocess.run(
        ["git", "patch-id", mode],
        input=patch,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()[0]


@pytest.mark.parametrize("proof", ["squash", "reflog"])
def test_patch_identity_counts_indentation(world, proof):
    from worktrees import merged

    world.commit("a.py", "for x in xs:\n    pass\n")
    wt = world.worktree("feature")
    world.commit("a.py", "for x in xs:\n    pass\n    return 1\n", at=wt)
    world.git("merge", "--quiet", "--squash", "feature")
    world.git("commit", "--quiet", "-m", "squash")
    # Out of the loop: another program, whose patch differs from the head's
    # only in the whitespace of the line it adds.
    dedent = "for x in xs:\n    pass\nreturn 1\n"
    if proof == "squash":
        tip = world.commit("a.py", dedent, at=wt)
        assert not merged.squash_matches("refs/heads/feature", "refs/heads/main")
    else:
        tip = world.commit("a.py", dedent, at=world.worktree("other", "main~1"))
        assert not merged.change_in(tip, world.git("rev-parse", "main"))

    # git's default strips whitespace and reads the two as one change.
    stable = [_patch_id(world, "--stable", "main~1", r) for r in (tip, "main")]
    verbatim = [_patch_id(world, "--verbatim", "main~1", r) for r in (tip, "main")]
    assert stable[0] == stable[1]
    assert verbatim[0] != verbatim[1]


@pytest.mark.parametrize(
    "entry", ["gw prune", "gw remove", "gw branch status", "gw branch prune"]
)
def test_git_without_verbatim_patch_ids_fails_and_deletes_nothing(world, entry):
    """Git before 2.39 has no `patch-id --verbatim`. An assessment whose
    proof needs a patch-id exits 1 naming the option: a proof that could not
    be asked is not a proof."""
    import os
    import sys

    from conftest import argv, env_for

    stub = world.root / "old-git"
    stub.mkdir()
    stub.joinpath("git").write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"real = {shutil.which('git')!r}\n"
        "if '--verbatim' in sys.argv:\n"
        '    sys.stderr.write("error: unknown option `verbatim\'\\n")\n'
        "    raise SystemExit(129)\n"
        "os.execv(real, [real, *sys.argv[1:]])\n"
    )
    stub.joinpath("git").chmod(0o755)
    wt = world.worktree("squashed")
    world.commit("squashed.txt", at=wt)
    world.git("merge", "--quiet", "--squash", "squashed")
    world.git("commit", "--quiet", "-m", "squash")
    # The head edits the file afterwards, so only squash proof can say.
    world.commit("squashed.txt", "later\n")
    loose = entry.startswith("gw branch")
    if loose:
        world.git("worktree", "remove", str(wt))
    target = ["squashed"] if entry in ("gw remove", "gw branch prune") else []
    env = env_for(world)
    result = subprocess.run(
        argv(entry, *target, "--json"),
        cwd=world.repo,
        capture_output=True,
        text=True,
        env={**env, "PATH": f"{stub}{os.pathsep}{env['PATH']}"},
    )
    assert result.returncode == 1
    assert "unknown option `verbatim'" in result.stdout + result.stderr
    if loose:
        row = json.loads(result.stdout)["verdicts"][0]
        assert (row["branch"], row["verdict"], row["eligible"]) == (
            "squashed",
            "keep",
            False,
        )
    assert world.git("rev-parse", "--verify", "refs/heads/squashed")


@pytest.mark.parametrize(
    "key,value",
    [
        ("diff.ignoreSubmodules", "all"),
        ("diff.submodule", "log"),
        ("diff.submodule", "diff"),
    ],
)
def test_squash_patch_identity_includes_submodule_targets(world, key, value):
    from worktrees import merged

    world.commit("file", "before\n")
    base = world.git("rev-parse", "main")
    wt = world.worktree("feature")
    world.git("update-index", "--add", "--cacheinfo", "160000", base, "module", at=wt)
    world.commit("file", "feature\n", at=wt)
    other = world.commit("other")
    world.git("update-index", "--add", "--cacheinfo", "160000", other, "module")
    world.commit("file", "feature\n")
    world.git("config", key, value)
    assert not merged.squash_matches("refs/heads/feature", "refs/heads/main")


@pytest.mark.parametrize("source", ["gitmodules", "config"])
def test_content_proof_includes_submodules_ignored_by_configuration(world, source):
    from worktrees import merged

    text = '[submodule "module"]\n path = module\n url = https://example.invalid/module.git\n'
    if source == "gitmodules":
        text += " ignore = all\n"
    world.commit(".gitmodules", text)
    if source == "config":
        world.git("config", "submodule.module.ignore", "all")
    world.commit("file", "before\n")
    base = world.git("rev-parse", "main")
    wt = world.worktree("feature")
    world.git("update-index", "--add", "--cacheinfo", "160000", base, "module", at=wt)
    world.commit("file", "feature\n", at=wt)
    other = world.commit("other")
    world.git("update-index", "--add", "--cacheinfo", "160000", other, "module")
    world.commit("file", "feature\n")
    assert not merged.content_matches("refs/heads/feature", "refs/heads/main")


def test_named_checked_out_branch_is_not_reported_as_loose(world):
    wt = finished(world)
    assert rows(world, "gw branch status", "done") == []
    assert wt.exists()


def test_stashes_protect_loose_finished_branches(world):
    wt = finished(world)
    (wt / "README").write_text("saved")
    world.git("stash", "push", "-m", "saved", at=wt)
    stash = world.git("rev-parse", "refs/stash")
    world.git("worktree", "remove", str(wt))
    row = rows(world, "gw branch status", "done")[0]
    assert row["verdict"] == "remove"
    assert row["stashes"] == [stash]
    assert not row["eligible"]
    result = run(world, "gw branch prune", "done", "--yes", "--json")
    assert result.returncode == 3, result.stderr
    assert json.loads(result.stdout)["removed"] == []
    assert world.git("rev-parse", "done") == row["sha"]
    assert world.git("rev-parse", "refs/stash") == stash


@pytest.mark.parametrize("detached", [False, True])
def test_main_checkout_is_never_eligible(world, detached):
    finished(world)
    if detached:
        world.git("checkout", "--quiet", "--detach")
    row = next(r for r in rows(world) if r["path"] == str(world.repo))
    assert not row["eligible"]
    assert "main checkout" in row["why"]


@pytest.mark.parametrize("name", ["main", "master", "trunk"])
def test_protected_branch_deletion_names_rule(world, name):
    world.git("branch", "master")
    world.git("branch", "trunk")
    world.git("remote", "add", "origin", "https://example.test/repo.git")
    world.git("update-ref", "refs/remotes/origin/trunk", "trunk")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    sha = world.git("rev-parse", f"refs/heads/{name}")
    result = run(world, "gw branch prune", name, "--yes", "--json")
    assert result.returncode == 3, result.stderr
    assert "protected branch" in result.stderr
    assert world.git("rev-parse", f"refs/heads/{name}") == sha


@pytest.mark.parametrize(
    "history,want",
    [
        ("unfinished", ("keep", "unknown")),
        ("fast-forward", ("remove", "merged")),
        ("merge", ("remove", "merged")),
        ("squash", ("remove", "merged")),
    ],
)
def test_invalid_merged_request_preserves_independent_proof(
    world, network, history, want
):
    from test_branch_forge import evidence, stub
    from test_branches import cli, local_branch

    local_branch(world)
    if history in ("fast-forward", "merge"):
        world.git(
            "merge",
            "--quiet",
            "--ff-only" if history == "fast-forward" else "--no-ff",
            "-m",
            "merged",
            "feature",
        )
    elif history == "squash":
        world.git("merge", "--quiet", "--squash", "feature")
        world.git("commit", "--quiet", "-m", "squash")
    world.git("remote", "add", "origin", "git@github.com:owner/repo.git")
    world.git("update-ref", "refs/remotes/origin/main", "main")
    # Off the head's first-parent history, so the target alone invalidates it.
    request = evidence(
        world, "github", baseRefName="other", mergeCommit={"oid": "0" * 40}
    )
    env = stub(world, "github", [request], network)
    result = cli(world, "branch", "status", "feature", "--json", env=env)
    assert result.returncode == 0, result.stderr
    row = json.loads(result.stdout)["verdicts"][0]
    assert (row["verdict"], row["reason"]) == want
    wt = world.root / "feature"
    world.git("worktree", "add", "--quiet", str(wt), "feature")
    preview = cli(world, "prune", "--json", env=env)
    assert preview.returncode == 0, preview.stderr
    attached = next(
        r for r in json.loads(preview.stdout)["verdicts"] if r["branch"] == "feature"
    )
    assert (attached["verdict"], attached["reason"]) == want
    assert attached["proof"] == row["proof"]


def test_ignored_files_never_prove_an_unfinished_branch(world):
    from test_cli import run_on_a_terminal

    world.commit(".gitignore", ".env\n")
    wt = world.worktree("busy")
    sha = world.commit("unfinished", at=wt)
    (wt / ".env").write_text("secret")
    refused = run(world, "gw remove", "busy", "--yes")
    assert refused.returncode != 0
    assert wt.exists()
    assert world.git("rev-parse", "refs/heads/busy") == sha
    code, output = run_on_a_terminal(
        world,
        "gw remove",
        "busy",
        "--keep-branch",
        answer="y\n",
    )
    assert code == 0, output
    assert not wt.exists()
    assert world.git("rev-parse", "refs/heads/busy") == sha


@pytest.mark.parametrize("entry", ["gw branch status", "gw branch prune", "gw remove"])
def test_first_parent_history_is_reused_through_rechecks(world, entry):
    from worktrees import cli
    from worktrees.git import options

    if entry == "gw remove":
        world.worktree("empty")
        args = ["empty", "--yes"]
    else:
        world.merged_branch("one")
        world.merged_branch("two")
        args = ["--json"] + (
            ["one", "two", "--yes"] if entry == "gw branch prune" else []
        )
    cli.gw([*entry.split()[1:], *args])
    calls = [argv for argv in options.log if "--first-parent" in argv]
    assert len(calls) == 1, calls


@pytest.mark.parametrize(
    "history,want", [("historical", "remove"), ("different-bytes", "keep")]
)
def test_non_utf8_patch_data_preserves_squash_proof(world, history, want):
    world.commit("file", "before\n")
    wt = world.worktree("feature")
    (wt / "file").write_bytes(b"caf\xe9\n")
    world.git("add", "file", at=wt)
    world.git("commit", "--quiet", "-m", "feature", at=wt)
    (world.repo / "file").write_bytes(
        b"caf\xe9\n" if history == "historical" else b"caf\xff\n"
    )
    world.git("add", "file")
    world.git("commit", "--quiet", "-m", "upstream change")
    world.commit("file", "later upstream edit\n")
    world.git("worktree", "remove", str(wt))
    loose = rows(world, "gw branch status", "feature")[0]
    assert loose["verdict"] == want
    if history == "historical":
        assert loose["proof"] == "squash"
    world.git("worktree", "add", "--quiet", str(wt), "feature")
    attached = next(row for row in rows(world) if row["branch"] == "feature")
    assert attached["verdict"] == want
    assert attached["proof"] == loose["proof"]


def test_git_wrapper_round_trips_non_utf8_standard_input(world):
    import subprocess

    from worktrees.git import git

    @git("hash-object --stdin")
    def hash_input():
        """Hash data without storing an object."""

    value = b"caf\xe9\xff\n"
    expected = subprocess.run(
        ["git", "hash-object", "--stdin"], input=value, capture_output=True, check=True
    ).stdout.decode()
    assert (
        hash_input(input=value.decode("utf-8", "surrogateescape")).out.strip()
        == expected.strip()
    )


def test_unrelated_equal_trees_are_unknown_for_loose_and_checked_out_branches(world):
    world.git("checkout", "--quiet", "--orphan", "feature")
    world.git("commit", "--quiet", "-m", "independent root")
    world.git("checkout", "--quiet", "main")
    assert world.git("rev-parse", "feature^{tree}") == world.git(
        "rev-parse", "main^{tree}"
    )
    row = rows(world, "gw branch status", "feature")[0]
    assert (row["verdict"], row["reason"]) == ("keep", "unknown")
    assert not row["eligible"]
    assert "no common history" in row["why"]
    wt = world.root / "feature"
    world.git("worktree", "add", "--quiet", str(wt), "feature")
    attached = next(row for row in rows(world) if row["branch"] == "feature")
    assert (attached["verdict"], attached["reason"]) == ("keep", "unknown")
    assert not attached["eligible"]


@pytest.mark.parametrize("entry,prefix", [("gw prune", ()), ("gw", ("prune",))])
def test_mutating_prune_rejects_only_before_any_changes(world, entry, prefix):
    done = finished(world)
    gone = world.worktree("gone")
    shutil.rmtree(gone)
    before = snapshot(world.repo)
    records = world.git("worktree", "list", "--porcelain")
    refs = world.git("show-ref")
    result = run(world, entry, *prefix, "--only", "keep", "--yes", "--json")
    assert result.returncode == 2, result.stderr
    assert "--only" in result.stderr and "--yes" in result.stderr
    assert done.exists()
    assert snapshot(world.repo) == before
    assert world.git("worktree", "list", "--porcelain") == records
    assert world.git("show-ref") == refs


@pytest.mark.parametrize("name", ["main", "master"])
def test_finished_protected_names_are_ineligible_by_name_alone(world, name):
    side = world.merged_branch("side")
    world.git("branch", "trunk")
    world.git("switch", "--quiet", "-c", "holding")
    world.git("update-ref", "refs/heads/main", side)
    world.git("branch", "master", side)
    world.git("branch", "ordinary", side)
    world.git("remote", "add", "origin", "https://example.test/repo.git")
    world.git("update-ref", "refs/remotes/origin/trunk", "trunk")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    loose = {row["branch"]: row for row in rows(world, "gw branch status")}
    assert loose["ordinary"]["verdict"] == "remove"
    assert loose["ordinary"]["eligible"]
    assert (loose[name]["verdict"], loose[name]["reason"]) == ("keep", "protected")
    assert loose[name]["proof"]
    assert not loose[name]["eligible"]
    assert loose[name]["protections"] == ["it is a protected branch"]
    wt = world.root / name
    world.git("worktree", "add", "--quiet", str(wt), name)
    attached = next(row for row in rows(world) if row["branch"] == name)
    assert (attached["verdict"], attached["reason"]) == ("keep", "protected")
    assert not attached["eligible"]
    assert attached["protections"] == ["it is a protected branch"]


def test_validated_forge_proof_precedes_unrelated_history(world, network):
    from test_branch_forge import evidence, stub
    from test_branches import cli

    world.git("checkout", "--quiet", "--orphan", "feature")
    world.git("commit", "--quiet", "-m", "independent root")
    world.git("checkout", "--quiet", "main")
    world.git("remote", "add", "origin", "git@github.com:owner/repo.git")
    world.git("update-ref", "refs/remotes/origin/main", "main")
    env = stub(world, "github", [evidence(world, "github")], network)
    result = cli(world, "branch", "status", "feature", "--json", env=env)
    assert result.returncode == 0, result.stderr
    row = json.loads(result.stdout)["verdicts"][0]
    assert row["verdict"] == "remove"
    assert row["proof"] == "forge"


@pytest.mark.parametrize("entry,prefix", [("gw prune", ()), ("gw", ("prune",))])
@pytest.mark.parametrize("mode", [(), ("--json",), ("--table",)])
def test_prune_metadata_preserves_eligible_rows_and_stale_registration(
    world, network, entry, prefix, mode
):
    from test_branches import cli as invoke

    world.commit(".gitignore", "*.secret\n")
    eligible = world.merged_worktree("eligible")
    blocked = world.merged_worktree("blocked")
    (blocked / "kept.secret").write_bytes(b"ignored\nbytes\x00")
    (blocked / "README").write_text("pending")
    world.git("stash", "push", "-qm", "pending", at=blocked)
    gone = world.worktree("gone")
    shutil.rmtree(gone)
    cache = world.repo / ".git" / "git-worktrees-sync.json"
    cache.write_text('{"sentinel": true}\n')
    before = snapshot(world.repo)
    worktrees_before = {str(p): snapshot(p) for p in (eligible, blocked)}
    records = world.git("worktree", "list", "--porcelain")
    refs = world.git("show-ref")
    stashes = world.git("stash", "list", "--format=%H")
    result = invoke(world, *prefix, *mode, entry=entry, env=network.env())
    assert result.returncode == 0, result.stderr
    assert snapshot(world.repo) == before
    assert {str(p): snapshot(p) for p in (eligible, blocked)} == worktrees_before
    assert world.git("worktree", "list", "--porcelain") == records
    assert world.git("show-ref") == refs
    assert world.git("stash", "list", "--format=%H") == stashes
    assert network.network_calls() == []
    assert not any(call[-2:] == ["worktree", "prune"] for call in network.calls())
    assert "git branch eligible " not in result.stderr
    assert "[y/N]" not in result.stderr
    if "--json" in mode:
        data = json.loads(result.stdout)
        row = next(v for v in data["verdicts"] if v["branch"] == "eligible")
        assert row["eligible"] and row["verdict"] == "remove"
        assert str(gone) in data["stale"]
        assert "head" in data and "lastSync" in data
    else:
        assert "VERDICT" in result.stdout and "ELIGIBLE" in result.stdout
        assert " eligible " in result.stdout and " blocked " in result.stdout


@pytest.mark.parametrize("mode", [(), ("--json",), ("--table",)])
@pytest.mark.parametrize("permission", [False, True])
def test_prune_yes_approves_metadata_modes_with_category_permissions(
    world, mode, permission
):
    world.commit(".gitignore", "*.secret\n")
    done = world.merged_worktree("done")
    (done / "kept.secret").write_bytes(b"keep until approved\n")
    (done / "README").write_text("pending")
    world.git("stash", "push", "-qm", "pending", at=done)
    tip = world.git("rev-parse", "done")
    result = run(
        world,
        "gw prune",
        *mode,
        "--yes",
        *(["--delete", "stashes"] if permission else []),
    )
    assert result.returncode == 0, result.stderr
    assert "[y/N]" not in result.stderr
    if "--json" in mode:
        data = json.loads(result.stdout)
        row = next(v for v in data["verdicts"] if v["branch"] == "done")
        assert row["verdict"] == "remove" and row["eligible"] == permission
        assert data["removed"] == (["done"] if permission else [])
        assert data["failed"] == 0
        assert "head" in data and "lastSync" in data
    else:
        assert "VERDICT" in result.stdout
    if permission:
        assert not done.exists()
        assert not world.git("branch", "--list", "done")
        assert f"git branch done {tip}" in result.stderr
        assert "  delete ignored   kept.secret, unrecoverable\n" in result.stderr
        assert "git stash store -m" in result.stderr
    else:
        assert (done / "kept.secret").read_bytes() == b"keep until approved\n"
        assert world.git("rev-parse", "done") == tip


def test_keep_branch_does_not_waive_proof_for_a_detached_worktree(world):
    """No branch keeps a detached worktree's commits, so they need proof."""
    wt = world.root / "detached"
    world.git("worktree", "add", "--quiet", "--detach", str(wt))
    tip = world.commit("detached work", at=wt)
    result = run(world, "gw remove", "--keep-branch", "--yes", str(wt))
    assert result.returncode != 0
    assert wt.exists()
    assert world.git("rev-parse", "HEAD", at=wt) == tip


def test_untracked_files_protect_under_show_untracked_files_no(world):
    wt = world.merged_worktree("done")
    (wt / "notes.txt").write_text("precious\n")
    world.git("config", "status.showUntrackedFiles", "no")
    row = next(r for r in rows(world) if r["branch"] == "done")
    assert not row["eligible"]
    assert "it has 1 untracked path" in row["protections"]
    result = run(world, "gw prune", "--yes")
    assert result.returncode == 0, result.stderr
    assert (wt / "notes.txt").exists()


# --------------------------------------------------------------------------
# reasons the evidence gives
# --------------------------------------------------------------------------


def _reset_away(world) -> tuple[Path, str]:
    """A merged branch whose reflogs alone hold a commit reset away before
    the merge."""
    wt = world.worktree("topic")
    lost = world.commit("dropped.txt", "work\n", at=wt)
    world.git("reset", "--quiet", "--hard", "main", at=wt)
    world.commit("kept.txt", "kept\n", at=wt)
    world.git("merge", "--quiet", "--no-ff", "-m", "merge", "topic")
    return wt, lost


def test_deleting_a_branch_drops_a_commit_only_its_reflogs_hold(world):
    """Raw git: the reflogs go with the worktree and the branch, and nothing
    reaches the commit after."""
    wt, lost = _reset_away(world)
    world.git("worktree", "remove", str(wt))
    world.git("branch", "-D", "topic")
    assert lost not in world.git("log", "--all", "--reflog", "--format=%H").split()


def test_prune_holds_back_a_row_whose_reflog_alone_holds_a_commit(world):
    """Only a --delete value that names reflog, after the diff is read, lets
    it go, and the disclosure says how to get the commit back."""
    wt, lost = _reset_away(world)
    row = next(r for r in rows(world) if r["branch"] == "topic")
    assert (row["verdict"], row["reason"]) == ("remove", "merged")
    assert row["needs"] == ["reflog"]
    assert row["protections"] == [
        "its reflog alone holds 1 commit(s) the head branch lacks; "
        f"see each with git show {lost[:12]}; pass --delete reflog"
    ]
    p = run(world, "gw prune", "--delete", "empty", "--yes")
    assert p.returncode == 0, p.stderr
    assert wt.exists()

    p = run(world, "gw prune", "--delete", "all", "--yes")
    assert p.returncode == 0, p.stderr
    assert not wt.exists()
    recover = f"git branch rescue-{lost[:7]} {lost}"
    assert (
        f"  delete reflog    {lost[:7]} dropped.txt, recover with:\n"
        f"                     {recover}\n"
    ) in p.stderr
    world.git(*shlex.split(recover)[1:])
    assert world.git("rev-parse", f"rescue-{lost[:7]}") == lost


def test_a_rebased_predecessor_whose_change_merged_holds_nothing_back(world):
    """A commit a rebase left behind is in the head when its patch is."""
    wt = world.worktree("topic")
    world.commit("change.txt", "x\n", at=wt)
    world.commit("other.txt", "o\n")
    world.git("rebase", "--quiet", "main", at=wt)
    world.git("merge", "--quiet", "--squash", "topic")
    world.git("commit", "--quiet", "-m", "squash topic")
    row = next(r for r in rows(world) if r["branch"] == "topic")
    assert (row["verdict"], row["reason"], row["eligible"]) == (
        "remove",
        "merged",
        True,
    )
    assert row["protections"] == []


@pytest.mark.parametrize(
    ("draft", "protected"), [("a\n", False), ("a\ndropped\n", True)]
)
def test_an_amended_draft_holds_back_only_a_change_the_head_lacks(
    world, draft, protected
):
    """A draft whose change merged into the head leaves the tree as it is
    holds nothing back, whatever its patch-id."""
    wt = world.worktree("topic")
    lost = world.commit("draft.txt", draft, at=wt)
    (wt / "draft.txt").write_text("a\n")
    (wt / "more.txt").write_text("more\n")
    world.git("add", "--", "draft.txt", "more.txt", at=wt)
    world.git("commit", "--quiet", "--amend", "--no-edit", at=wt)
    world.git("merge", "--quiet", "--squash", "topic")
    world.git("commit", "--quiet", "-m", "squash topic")
    world.commit("more.txt", "more\nlater\n")
    row = next(r for r in rows(world) if r["branch"] == "topic")
    assert (row["verdict"], row["reason"]) == ("remove", "merged")
    assert row["needs"] == (["reflog"] if protected else [])
    assert (lost[:12] in " ".join(row["protections"])) is protected


def _squashed_and_detached(world) -> tuple[Path, list[str]]:
    """A detached worktree whose HEAD reflog alone holds a branch that wrote
    one line three times before its squash merge."""
    wt = world.worktree("topic")
    made = [world.commit("topic.txt", f"{n}\n", at=wt) for n in "abc"]
    world.git("merge", "--quiet", "--squash", "topic")
    world.git("commit", "--quiet", "-m", "squash topic")
    world.git("checkout", "--quiet", "--detach", "main", at=wt)
    world.git("branch", "--quiet", "-D", "topic")
    return wt, made


@pytest.mark.parametrize("later", [False, True])
def test_a_squashed_branch_s_rewritten_commits_hold_nothing_back(world, later):
    """A detached worktree at the head is empty, which `--delete empty` lifts.
    The squash holds the branch's combined change, so the text its commits
    wrote on the way there is finished too, whatever the head did since."""
    from worktrees import merged

    wt, made = _squashed_and_detached(world)
    if later:
        world.commit("topic.txt", "later\n")
    # Each commit asked alone: the second conflicts with the squash.
    assert not merged.change_in(made[1], world.git("rev-parse", "main"))
    p = run(world, "gw remove", str(wt), "--delete", "empty", "--yes")
    assert p.returncode == 0, p.stderr
    assert "reflog" not in p.stderr
    assert not wt.exists()


@pytest.mark.parametrize("when", ["before", "after"])
def test_a_commit_outside_the_squashed_branch_is_still_held_back(world, when):
    """Reset away before the squash, or made on top of the merged tip."""
    wt = world.worktree("topic")
    if when == "before":
        world.commit("topic.txt", "draft\n", at=wt)
        lost = world.commit("topic.txt", "dropped\n", at=wt)
        world.git("reset", "--quiet", "--hard", "HEAD~1", at=wt)
    else:
        world.commit("topic.txt", "draft\n", at=wt)
    tip = world.commit("topic.txt", "final\n", at=wt)
    if when == "after":
        lost = world.commit("topic.txt", "more\n", at=wt)
    world.git("merge", "--quiet", "--squash", tip)
    world.git("commit", "--quiet", "-m", "squash topic")
    world.git("checkout", "--quiet", "--detach", "main", at=wt)
    world.git("branch", "--quiet", "-D", "topic")
    p = run(world, "gw remove", str(wt), "--delete", "empty", "--yes")
    assert p.returncode == 1, p.stderr
    assert (
        "its reflog alone holds 1 commit(s) the head branch lacks; "
        f"see each with git show {lost[:12]}; pass --delete empty --delete reflog"
    ) in p.stderr
    assert wt.exists()


def test_work_reverted_on_a_branch_that_matches_the_head_is_held_back(world):
    """The branch's tree is the head's, and the head never had its work."""
    wt = world.worktree("topic")
    lost = world.commit("work.txt", "work\n", at=wt)
    world.git("revert", "--no-edit", "HEAD", at=wt)
    world.git("checkout", "--quiet", "--detach", "main", at=wt)
    world.git("branch", "--quiet", "-D", "topic")
    p = run(world, "gw remove", str(wt), "--delete", "empty", "--yes")
    assert p.returncode == 1, p.stderr
    assert f"git show {lost[:12]}" in p.stderr
    assert wt.exists()


def test_keep_branch_takes_reflog_for_commits_only_the_worktree_saw(world):
    """--keep-branch keeps the branch's reflog, never the worktree's own."""
    wt = finished(world)
    world.git("checkout", "--quiet", "--detach", at=wt)
    lost = world.commit("detached.txt", "d\n", at=wt)
    world.git("checkout", "--quiet", "done", at=wt)

    p = run(world, "gw remove", str(wt), "--keep-branch", "--yes")
    assert p.returncode == 1, p.stderr
    assert f"git show {lost[:12]}; pass --delete reflog" in p.stderr
    assert wt.exists()
    p = run(world, "gw remove", str(wt), "--keep-branch", "--delete", "reflog", "--yes")
    assert p.returncode == 0, p.stderr
    assert not wt.exists()
    assert world.git("rev-parse", "--verify", "refs/heads/done")

    p = run(world, "gw remove", "done", "--keep-branch", "--delete", "empty")
    assert p.returncode == 2
    assert "--keep-branch takes only --delete reflog" in p.stderr


@pytest.mark.parametrize(
    "make",
    ["gw add", "git worktree add -b", "git branch --no-track", "gw branch create"],
)
def test_a_fresh_branch_reads_unused_however_it_was_made(world, make):
    """Each way a branch is made leaves a reflog entry, so `stale`, which
    removes, never takes a new one. `git branch --no-track` is what
    `gw fast-forward` runs to start the branch it moves to."""
    path = world.parent / ".worktrees" / "fresh" / world.repo.name
    if make == "gw add":
        p = run(world, "gw add", "fresh")
        assert p.returncode == 0, p.stderr
    elif make == "git worktree add -b":
        world.worktree("fresh")
    elif make == "git branch --no-track":
        world.git("branch", "--no-track", "fresh", "main")
        path.parent.mkdir(parents=True)
        world.git("worktree", "add", "--quiet", str(path), "fresh")
    else:
        path.parent.mkdir(parents=True)
        world.git("worktree", "add", "--quiet", "--detach", str(path), "main")
        p = run(world, "gw branch create", "fresh", at=path)
        assert p.returncode == 0, p.stderr
    row = next(r for r in rows(world) if r["branch"] == "fresh")
    assert (row["verdict"], row["reason"]) == ("keep", "unused")


def test_a_branch_with_nothing_of_its_own_and_no_reflog_left_is_stale(world):
    """Every commit it reaches is in the head, so nothing is lost; with
    reflogs turned off no branch has one, so none reads stale."""
    world.worktree("old")
    world.git("reflog", "expire", "--expire=now", "--all")
    row = next(r for r in rows(world) if r["branch"] == "old")
    assert (row["verdict"], row["reason"], row["eligible"]) == ("remove", "stale", True)
    world.git("config", "core.logAllRefUpdates", "false")
    row = next(r for r in rows(world) if r["branch"] == "old")
    assert (row["verdict"], row["reason"]) == ("keep", "unused")


def test_unmerged_commits_say_whether_a_remote_holds_them(world):
    world.commit("t.txt", "t\n", at=world.worktree("topic"))
    row = next(r for r in rows(world) if r["branch"] == "topic")
    assert (row["verdict"], row["reason"]) == ("keep", "unpushed")
    world.git("update-ref", "refs/remotes/origin/topic", "topic")
    row = next(r for r in rows(world) if r["branch"] == "topic")
    assert (row["verdict"], row["reason"]) == ("keep", "pushed")


def test_an_operation_in_progress_keeps_a_finished_worktree(world):
    wt = finished(world)
    world.git("bisect", "start", at=wt)
    row = next(r for r in rows(world) if r["path"] == str(wt))
    assert (row["verdict"], row["reason"]) == ("keep", "in-progress")
    assert "a bisect is in progress in it" in row["protections"]
    assert not row["eligible"]


PROOFS = "git-worktrees-proofs.json"


def _squashed_and_unfinished(world) -> tuple[str, str]:
    """A worktree whose change went in by squash and one still unmerged."""
    squashed = world.worktree("squashed")
    world.commit("squashed.txt", at=squashed)
    world.git("merge", "--quiet", "--squash", "squashed")
    world.git("commit", "--quiet", "-m", "squash")
    world.commit("unfinished.txt", at=world.worktree("unfinished"))
    return (
        world.git("rev-parse", "squashed"),
        world.git("rev-parse", "unfinished"),
    )


def _verdicts(world) -> tuple[dict, str]:
    p = run(world, "gw prune", "--json", "-v")
    assert p.returncode == 0, p.stderr
    found = {v["branch"]: v for v in json.loads(p.stdout)["verdicts"]}
    return found, p.stderr


def test_a_proof_is_asked_once_and_kept_while_the_head_stands(world):
    """A proof is a fact about two commits, so the second assessment reads
    it from the Git common directory and runs none of its git commands, a
    yes or a no alike. The checkout's own state is read every time."""
    squashed, unfinished = _squashed_and_unfinished(world)
    first, log = _verdicts(world)
    assert "patch-id" in log and "status --porcelain" in log
    saved = json.loads((world.repo / ".git" / PROOFS).read_text())
    assert saved["head"] == world.git("rev-parse", "main")
    assert saved["rules"] == 3
    assert saved["proof"][squashed][0] == "squash"
    assert saved["proof"][unfinished] is None

    second, log = _verdicts(world)
    assert second == first
    assert second["squashed"]["proof"] == "squash" and second["squashed"]["eligible"]
    assert second["unfinished"]["reason"] == "unpushed"
    for asked in ("patch-id", "diff-tree", "merge-base --is-ancestor"):
        assert asked not in log, log
    assert log.count("status --porcelain") == 2


def test_a_kept_proof_never_hides_what_a_checkout_holds_now(world):
    """Only the proof is kept. A file written after the first assessment
    holds its worktree back in the next."""
    _squashed_and_unfinished(world)
    first, _ = _verdicts(world)
    assert first["squashed"]["eligible"]
    (world.parent / ".worktrees" / "squashed" / world.repo.name / "new").write_text("x")
    second, _ = _verdicts(world)
    assert second["squashed"]["reason"] == "uncommitted"
    assert not second["squashed"]["eligible"]


def test_proofs_start_again_when_the_head_moves(world):
    """The file holds one head's proofs: a no against the old head says
    nothing of the new one, which may have merged the branch."""
    _, unfinished = _squashed_and_unfinished(world)
    first, _ = _verdicts(world)
    assert first["unfinished"]["verdict"] == "keep"
    world.git("merge", "--quiet", "--squash", "unfinished")
    world.git("commit", "--quiet", "-m", "squash unfinished")
    second, log = _verdicts(world)
    assert "patch-id" in log
    assert (second["unfinished"]["verdict"], second["unfinished"]["proof"]) == (
        "remove",
        "squash",
    )
    saved = json.loads((world.repo / ".git" / PROOFS).read_text())
    assert saved["head"] == world.git("rev-parse", "main")
    assert saved["proof"][unfinished][0] == "squash"


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        "[]",
        '{"rules": 3, "head": 7}',
        '{"rules": 3, "head": "HEAD", "proof": {"SHA": ["squash"]}}',
        '{"rules": 3, "head": "HEAD", "proof": {"SHA": ["forge", "said so"]}}',
        '{"rules": 3, "head": "HEAD", "proof": {"SHA": "merged"}}',
        '{"rules": 3, "head": "HEAD", "proof": []}',
        # Written under the rule whose patch-ids ignored whitespace.
        '{"head": "HEAD", "proof": {"SHA": ["squash", "patch"]}}',
        '{"rules": 1, "head": "HEAD", "proof": {"SHA": ["squash", "patch"]}}',
    ],
)
def test_a_malformed_proof_is_never_evidence(world, payload):
    """A hand-written or damaged entry claiming an unmerged branch merged
    is asked again, not believed."""
    _, unfinished = _squashed_and_unfinished(world)
    head = world.git("rev-parse", "main")
    (world.repo / ".git" / PROOFS).write_text(
        payload.replace("HEAD", head).replace("SHA", unfinished)
    )
    found, log = _verdicts(world)
    assert found["unfinished"]["verdict"] == "keep"
    assert found["unfinished"]["proof"] == ""
    assert "patch-id" in log


def exited_pid() -> int:
    """A pid whose process has exited, as a crashed session's has."""
    proc = subprocess.Popen(["true"])
    proc.wait()
    return proc.pid


def claude_lock(world, path: Path, pid: int) -> str:
    """The lock Claude Code takes on the worktree a session works in."""
    reason = f"claude agent a1b2c3 (pid {pid})"
    world.git("worktree", "lock", "--reason", reason, str(path))
    return reason


def test_git_refuses_to_remove_a_locked_worktree_whatever_holds_the_lock(world):
    """The raw behaviour: a lock outlives the process that took it, and
    `git worktree remove` refuses it all the same."""
    done = world.merged_worktree("done")
    claude_lock(world, done, exited_pid())
    raw = subprocess.run(
        ["git", "-C", str(world.repo), "worktree", "remove", str(done)],
        capture_output=True,
        text=True,
    )
    assert raw.returncode != 0
    assert "locked" in raw.stderr
    assert done.exists()


@pytest.mark.parametrize("entry", ["gw prune", "gw remove"])
def test_a_lock_whose_holder_exited_needs_delete_stale_lock(world, entry):
    done = world.merged_worktree("done")
    pid = exited_pid()
    reason = claude_lock(world, done, pid)
    target = (str(done),) if entry == "gw remove" else ()
    row = next(r for r in rows(world, entry, *target) if r["path"] == str(done))
    assert (row["verdict"], row["reason"], row["eligible"]) == (
        "remove",
        "merged",
        False,
    )
    assert row["needs"] == ["stale-lock"]
    assert row["protections"] == [
        f"it is locked by pid {pid}, which has exited ({reason}); "
        "pass --delete stale-lock"
    ]

    kept = run(world, entry, *target, "--yes")
    assert done.exists(), kept.stderr

    removed = run(world, entry, *target, "--delete", "stale-lock", "--yes")
    assert removed.returncode == 0, removed.stderr
    assert not done.exists()
    assert str(done) not in world.git("worktree", "list", "--porcelain")


@pytest.mark.parametrize("holder", ["alive", "plain", "foreign"])
def test_a_lock_nothing_proves_stale_names_the_unlock_to_run_by_hand(world, holder):
    done = world.merged_worktree("done")
    if holder == "alive":
        # The test runner outlives the gw it starts.
        claude_lock(world, done, os.getpid())
    elif holder == "plain":
        world.git("worktree", "lock", str(done))
    else:
        world.git("worktree", "lock", "--reason", "on a USB disk", str(done))
    found = rows(world, "gw prune", "--delete", "all")
    row = next(r for r in found if r["path"] == str(done))
    assert (row["verdict"], row["reason"], row["eligible"]) == ("keep", "locked", False)
    assert row["needs"] == []
    unlock = f"git worktree unlock {shlex.quote(str(done))}"
    assert row["protections"][0].endswith(
        f"once you have checked that the lock no longer holds, run {unlock} and retry"
    )
    if holder == "foreign":
        assert row["protections"][0].startswith("it is locked (on a USB disk); ")

    result = run(world, "gw prune", "--delete", "all", "--yes")
    assert result.returncode == 0, result.stderr
    assert done.exists()


def test_a_lock_taken_after_assessment_refuses_the_removal(world, monkeypatch):
    """The recheck compares the lock's reason, so a session that locks the
    worktree after a stale lock was assessed keeps it."""
    from worktrees import repo, verdicts, worktree

    done = world.merged_worktree("done")
    claude_lock(world, done, exited_pid())
    monkeypatch.chdir(world.repo)
    head = repo.head(world.repo)
    [row] = worktree.removable(
        "done",
        head.ref or "",
        head.branch,
        repo=world.repo,
        ask_forge=False,
        permissions=verdicts.PERMISSIONS,
    )
    assert row.eligible
    world.git("worktree", "unlock", str(done))
    claude_lock(world, done, os.getpid())
    outcome = worktree.remove(row, lambda line: None, repo=world.repo)
    assert not outcome.worktree_removed
    assert "worktree changed after assessment" in outcome.failed[0]
    assert done.exists()


@contextlib.contextmanager
def a_process_in(path):
    """A process whose working directory is `path`, as a session's is."""
    proc = subprocess.Popen(["sleep", "60"], cwd=path)
    try:
        yield proc.pid
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.parametrize("entry", ["gw prune", "gw remove"])
def test_a_moved_repository_keeps_its_worktrees_until_they_are_relinked(world, entry):
    """git lists them as if nothing were wrong, and cannot open any of them."""
    done = world.merged_worktree("done")
    moved = world.repo.rename(world.repo.with_name("moved"))
    listed = world.git("worktree", "list", "--porcelain", at=moved)
    assert str(done) in listed and "prunable" not in listed
    raw = subprocess.run(
        ["git", "status"], cwd=done, capture_output=True, text=True, env=env_for(world)
    )
    assert raw.returncode == 128

    flags = (*((str(done),) if entry == "gw remove" else ()), "--delete", "all")
    [row] = [r for r in rows(world, entry, *flags, at=moved) if r["path"] == str(done)]
    assert (row["verdict"], row["reason"], row["eligible"], row["needs"]) == (
        "keep",
        "unreadable",
        False,
        [],
    )
    [protection] = row["protections"]
    assert raw.stderr.strip() in protection
    assert protection.endswith("run git worktree repair")
    run(world, entry, *flags, "--yes", at=moved)
    assert done.exists()

    world.git("worktree", "repair", at=moved)
    [row] = [r for r in rows(world, entry, *flags, at=moved) if r["path"] == str(done)]
    assert (row["reason"], row["eligible"]) == ("merged", True)


def test_git_removes_a_worktree_a_process_stands_in(world):
    """The raw behaviour: nothing in git says a session is working there."""
    done = world.merged_worktree("done")
    with a_process_in(done):
        world.git("worktree", "remove", str(done))
    assert not done.exists()


@pytest.mark.parametrize("entry", ["gw prune", "gw remove"])
def test_a_worktree_a_process_stands_in_is_kept(world, entry):
    """Below its top level counts, and no --delete value lifts it."""
    done = world.merged_worktree("done")
    (done / "sub").mkdir()
    target = (str(done),) if entry == "gw remove" else ()
    flags = (*target, "--delete", "all")
    with a_process_in(done / "sub") as pid:
        row = next(r for r in rows(world, entry, *flags) if r["path"] == str(done))
        assert (row["verdict"], row["reason"], row["eligible"]) == (
            "keep",
            "in-use",
            False,
        )
        assert row["protections"] == [
            f"sleep (pid {pid}) is running in it; once each has exited or "
            "changed directory, retry; list them with "
            f"ps -o pid,tty,command -p {pid}"
        ]
        assert row["needs"] == []
        result = run(world, entry, *flags, "--yes")
        assert f"sleep (pid {pid}) is running in it" in result.stderr + result.stdout
        assert done.exists()
    row = next(r for r in rows(world, entry, *flags) if r["path"] == str(done))
    assert (row["verdict"], row["reason"], row["eligible"]) == (
        "remove",
        "merged",
        True,
    )


def test_the_shell_that_runs_gw_is_not_a_process_in_its_worktree(world):
    """gw and the processes above it stand where the caller does, which
    `current` already says."""
    done = world.merged_worktree("done")
    result = subprocess.run(
        ["sh", "-c", shlex.join(argv("gw prune", "--json")) + "; true"],
        cwd=done,
        capture_output=True,
        text=True,
        env=env_for(world),
    )
    row = next(
        r for r in json.loads(result.stdout)["verdicts"] if r["path"] == str(done)
    )
    assert row["protections"] == ["you are standing in it"]


def test_a_process_that_arrives_after_assessment_refuses_the_removal(
    world, monkeypatch
):
    from worktrees import repo, worktree

    done = world.merged_worktree("done")
    monkeypatch.chdir(world.repo)
    head = repo.head(world.repo)
    [row] = worktree.removable(
        "done", head.ref or "", head.branch, repo=world.repo, ask_forge=False
    )
    assert row.eligible
    with a_process_in(done) as pid:
        outcome = worktree.remove(row, lambda line: None, repo=world.repo)
    assert not outcome.worktree_removed
    assert f"sleep (pid {pid}) is running in it" in outcome.failed[0]
    assert done.exists()


def test_an_in_use_protection_names_three_processes_and_lists_them_all():
    from worktrees import verdicts

    fact = verdicts.in_use_fact([(1, "a"), (2, "b"), (3, "c"), (4, "d"), (5, "e")])
    assert fact.brief == (
        "a (pid 1), b (pid 2), c (pid 3) and 2 more are running in it; once "
        "each has exited or changed directory, retry; list them with:"
    )
    assert fact.commands == ("ps -o pid,tty,command -p 1,2,3,4,5",)
    assert (fact.code, fact.value) == ("in-use", "")


def test_a_worktree_is_kept_when_the_processes_cannot_be_listed(world, monkeypatch):
    """Nothing says the worktree is free, so no --delete value frees it."""
    from worktrees import occupants, repo, verdicts, worktree

    def unlisted(paths):
        raise OSError("no /proc and no libproc here")

    world.merged_worktree("done")
    monkeypatch.chdir(world.repo)
    monkeypatch.setattr(occupants, "standing_in", unlisted)
    head = repo.head(world.repo)
    [row] = worktree.removable(
        "done",
        head.ref or "",
        head.branch,
        repo=world.repo,
        ask_forge=False,
        permissions=verdicts.PERMISSIONS,
    )
    assert (row.verdict, row.reason, row.eligible) == ("keep", "in-use", False)
    assert row.protections == [
        "it may be in use: the running processes could not be listed "
        "(no /proc and no libproc here)"
    ]


def test_a_listing_that_holds_no_process_is_a_failed_one(monkeypatch):
    """Both readers skip a process they cannot read, so one that could read
    none, this process included, would otherwise say nobody is anywhere."""
    from worktrees import occupants

    monkeypatch.setattr(occupants, "_from_proc", lambda: iter(()))
    monkeypatch.setattr(occupants, "_from_libproc", lambda: iter(()))
    with pytest.raises(OSError, match="this process is not in the listing"):
        occupants.standing_in(["/nowhere"])
