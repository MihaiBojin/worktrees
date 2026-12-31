"""push: the branch you stand on, sent to the default remote."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from conftest import argv, env_for, online

from worktrees import releasetools
from worktrees.errors import Refused


def gw_push(world, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv("gw push", *args),
        cwd=str(world.repo),
        capture_output=True,
        text=True,
        env={**online(world), **env},
    )


def upstream(world) -> Path:
    """A bare remote holding main, fetched, with origin/HEAD set."""
    bare = world.root / "upstream.git"
    world.git("init", "--quiet", "--bare", str(bare))
    world.git("remote", "add", "origin", str(bare))
    world.git("push", "--quiet", "origin", "main")
    world.git("fetch", "--quiet", "origin")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    return bare


def direct(world, branch: str = "main") -> None:
    """The remote head branch excepts pull requests, as a repository that
    publishes directly declares it."""
    world.commit(
        ".releasetools.yaml", "conventions:\n  except: [merge-by-pull-request]\n"
    )
    world.git("push", "--quiet", "origin", branch)


def on_remote(bare: Path, branch: str) -> str:
    found = subprocess.run(
        ["git", "--git-dir", str(bare), "rev-parse", "--verify", "--quiet", branch],
        capture_output=True,
        text=True,
    )
    return found.stdout.strip()


def other_clone(world, bare: Path) -> Path:
    there = world.root / "other"
    world.git("clone", "--quiet", str(bare), str(there))
    return there


def pushed(world, branch: str = "fix-parser") -> None:
    """The branch on the remote and tracked, as `gw push` leaves it."""
    world.git("push", "--quiet", "--set-upstream", "origin", branch)


def raw_push(world, branch: str = "fix-parser") -> subprocess.CompletedProcess:
    """What an agent ran by hand after its own rebase."""
    return subprocess.run(
        ["git", "push", "--force-with-lease", "--force-if-includes", "origin", branch],
        cwd=world.repo,
        capture_output=True,
        text=True,
    )


def test_a_branch_the_remote_lacks_goes_with_set_upstream(world) -> None:
    bare = upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    tip = world.commit("fix.txt", "w\n")

    p = gw_push(world, "--json")
    assert p.returncode == 0, p.stderr
    payload = json.loads(p.stdout)
    assert {k: payload[k] for k in ("branch", "remote", "pushed", "previous")} == {
        "branch": "fix-parser",
        "remote": "origin",
        "pushed": tip,
        "previous": "",
    }
    assert payload["refused"] == ""
    assert {"head", "lastSync"} <= set(payload)
    assert on_remote(bare, "fix-parser") == tip
    assert world.git("rev-parse", "--abbrev-ref", "fix-parser@{upstream}") == (
        "origin/fix-parser"
    )


@pytest.mark.parametrize("args", [(), ("--ff-only",)])
def test_branch_push_leaves_reachable_tags_local(world, args) -> None:
    bare = upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.git("config", "push.followTags", "true")
    for version in ("1", "2"):
        tip = world.commit("fix.txt", version)
        world.git("tag", "-a", "-m", "release", "v" + version)
        result = gw_push(world, *args, "--json")
        assert result.returncode == 0, result.stderr
        assert on_remote(bare, "refs/heads/fix-parser") == tip
        assert on_remote(bare, "refs/tags/v" + version) == ""


def test_a_branch_already_on_the_remote_pushes_nothing(world) -> None:
    upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    tip = world.commit("fix.txt", "w\n")
    pushed(world)

    p = gw_push(world, "--json")
    assert p.returncode == 0, p.stderr
    payload = json.loads(p.stdout)
    assert (payload["pushed"], payload["previous"]) == ("", tip)


def test_a_local_rebase_onto_main_with_new_commits_is_pushed(world) -> None:
    """The ordinary case: rebased here onto a newer main, one commit more."""
    bare = upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    old = world.commit("fix.txt", "w\n")
    pushed(world)
    there = other_clone(world, bare)
    world.commit("main.txt", "m\n", at=there)
    world.git("push", "--quiet", "origin", "main", at=there)
    world.git("fetch", "--quiet", "origin")
    world.git("rebase", "--quiet", "origin/main")
    tip = world.commit("more.txt", "x\n")

    p = gw_push(world, "--json")
    assert p.returncode == 0, p.stderr
    payload = json.loads(p.stdout)
    assert (payload["pushed"], payload["previous"]) == (tip, old)
    assert on_remote(bare, "fix-parser") == tip


def dropped_from_here(world, bare: Path) -> str:
    """Another clone's commit on the branch, fetched, then dropped here by a
    rebase that never saw it go; that commit."""
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("fix.txt", "w\n")
    pushed(world)
    there = other_clone(world, bare)
    world.git("switch", "--quiet", "fix-parser", at=there)
    theirs = world.commit("theirs.txt", "t\n", at=there)
    world.git("push", "--quiet", "origin", "fix-parser", at=there)
    world.git("pull", "--quiet", "--ff-only")
    world.git("rebase", "--quiet", "--onto", f"{theirs}^", theirs)
    world.commit("mine.txt", "m\n")
    return theirs


def test_a_raw_leased_push_deletes_a_commit_the_branch_dropped(world) -> None:
    """The remote tip is in the branch's reflog, so --force-if-includes lets
    the push through, and the other clone's commit is gone."""
    bare = upstream(world)
    theirs = dropped_from_here(world, bare)

    p = raw_push(world)
    assert p.returncode == 0, p.stderr
    gone = subprocess.run(
        [
            "git",
            "--git-dir",
            str(bare),
            "merge-base",
            "--is-ancestor",
            theirs,
            "fix-parser",
        ],
    )
    assert gone.returncode == 1


def test_a_commit_only_the_remote_holds_is_refused(world) -> None:
    bare = upstream(world)
    theirs = dropped_from_here(world, bare)
    before = on_remote(bare, "fix-parser")

    p = gw_push(world, "--json")
    assert p.returncode == 3, p.stderr
    payload = json.loads(p.stdout)
    assert payload["refused"] == "remote-only"
    assert (payload["pushed"], payload["previous"]) == ("", before)
    assert theirs[:7] in p.stderr
    assert "gw fast-forward" in p.stderr
    assert "--replace" in p.stderr
    assert on_remote(bare, "fix-parser") == before


def remote_merge(world, bare: Path, conflict: bool = False) -> str:
    """Another clone merges main into the remote branch."""
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("README" if conflict else "fix.txt", "branch\n")
    pushed(world)
    there = other_clone(world, bare)
    world.commit("README" if conflict else "main.txt", "main\n", at=there)
    world.git("push", "--quiet", "origin", "main", at=there)
    world.git("switch", "--quiet", "fix-parser", at=there)
    merge = subprocess.run(
        ["git", "merge", "--no-ff", "--no-commit", "main"],
        cwd=there,
        capture_output=True,
        text=True,
    )
    assert merge.returncode == (1 if conflict else 0), merge.stderr
    if conflict:
        (there / "README").write_text("remote resolution\n")
        world.git("add", "--", "README", at=there)
    world.git("commit", "--quiet", "-m", "Update branch", at=there)
    merged = world.git("rev-parse", "HEAD", at=there)
    world.git("push", "--quiet", "origin", "fix-parser", at=there)
    return merged


def test_a_raw_leased_push_deletes_a_remote_merge(world) -> None:
    bare = upstream(world)
    merged = remote_merge(world, bare)
    world.git("pull", "--quiet", "--ff-only")
    world.git("rebase", "--quiet", "origin/main")
    tip = world.commit("more.txt", "m\n")

    p = raw_push(world)
    assert p.returncode == 0, p.stderr
    assert on_remote(bare, "fix-parser") == tip
    assert merged not in world.git("rev-list", tip).splitlines()


@pytest.mark.parametrize("conflict", [False, True])
def test_a_merge_only_the_remote_holds_is_refused(world, conflict: bool) -> None:
    bare = upstream(world)
    merged = remote_merge(world, bare, conflict)
    world.commit("more.txt", "m\n")

    p = gw_push(world, "--json")
    assert p.returncode == 3, p.stderr
    payload = json.loads(p.stdout)
    assert payload["refused"] == "remote-only"
    assert (payload["pushed"], payload["previous"]) == ("", merged)
    assert merged[:7] in p.stderr
    assert "Update branch" in p.stderr
    assert on_remote(bare, "fix-parser") == merged


def test_a_remote_merge_kept_in_the_branch_is_pushed(world) -> None:
    bare = upstream(world)
    remote_merge(world, bare, conflict=True)
    world.git("pull", "--quiet", "--ff-only")
    tip = world.commit("more.txt", "m\n")

    p = gw_push(world, "--json")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["pushed"] == tip
    assert on_remote(bare, "fix-parser") == tip


def test_replace_pushes_over_a_remote_merge(world) -> None:
    bare = upstream(world)
    merged = remote_merge(world, bare, conflict=True)
    tip = world.commit("more.txt", "m\n")

    p = gw_push(world, "--replace", "--json")
    assert p.returncode == 0, p.stderr
    payload = json.loads(p.stdout)
    assert (payload["pushed"], payload["previous"]) == (tip, merged)
    assert on_remote(bare, "fix-parser") == tip


def test_an_empty_commit_only_the_remote_holds_is_refused(world) -> None:
    bare = upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("fix.txt", "w\n")
    pushed(world)
    there = other_clone(world, bare)
    world.git("switch", "--quiet", "fix-parser", at=there)
    world.git("commit", "--quiet", "--allow-empty", "-m", "Trigger CI", at=there)
    empty = world.git("rev-parse", "HEAD", at=there)
    world.git("push", "--quiet", "origin", "fix-parser", at=there)
    world.commit("more.txt", "m\n")

    p = gw_push(world, "--json")
    assert p.returncode == 3, p.stderr
    assert json.loads(p.stdout)["refused"] == "remote-only"
    assert empty[:7] in p.stderr
    assert on_remote(bare, "fix-parser") == empty


def test_a_commit_of_its_own_rewritten_here_is_pushed_over(world) -> None:
    """An amend, or a conflict resolved in a rebase, changes a pushed
    commit's patch-id; the reflog says this clone made the commit."""
    bare = upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("fix.txt", "w\n")
    pushed(world)
    (world.repo / "fix.txt").write_text("better\n")
    world.git("commit", "--quiet", "--all", "--amend", "--no-edit")
    tip = world.git("rev-parse", "HEAD")

    p = gw_push(world, "--json")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["pushed"] == tip
    assert on_remote(bare, "fix-parser") == tip


def test_replace_pushes_over_another_clones_commit_edited_here(world) -> None:
    """A pulled commit amended here reads as one the branch lacks until a
    person says it is replaced."""
    bare = upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("fix.txt", "w\n")
    pushed(world)
    there = other_clone(world, bare)
    world.git("switch", "--quiet", "fix-parser", at=there)
    theirs = world.commit("theirs.txt", "t\n", at=there)
    world.git("push", "--quiet", "origin", "fix-parser", at=there)
    world.git("pull", "--quiet", "--ff-only")
    (world.repo / "theirs.txt").write_text("edited\n")
    world.git("commit", "--quiet", "--all", "--amend", "--no-edit")
    tip = world.git("rev-parse", "HEAD")

    refused = gw_push(world)
    assert refused.returncode == 3
    assert theirs[:7] in refused.stderr
    p = gw_push(world, "--replace", "--json")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["pushed"] == tip
    assert on_remote(bare, "fix-parser") == tip


@pytest.mark.parametrize("brought", ["rebase", "merge"])
def test_another_clones_commit_brought_in_and_dropped_here_is_refused(
    world, brought
) -> None:
    """A rebase onto the remote copy, or a merge of it, brings another
    clone's commit into the branch's reflog. Dropping it afterwards does
    not make it this clone's to delete."""
    bare = upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("fix.txt", "w\n")
    pushed(world)
    there = other_clone(world, bare)
    world.git("switch", "--quiet", "fix-parser", at=there)
    theirs = world.commit("theirs.txt", "t\n", at=there)
    world.git("push", "--quiet", "origin", "fix-parser", at=there)
    mine = world.commit("mine.txt", "m\n")
    world.git("fetch", "--quiet", "origin")
    if brought == "rebase":
        world.git("rebase", "--quiet", "origin/fix-parser")
        world.git("rebase", "--quiet", "--onto", f"{theirs}~1", theirs)
    else:
        world.git("merge", "--quiet", "--no-ff", "--no-commit", "origin/fix-parser")
        world.git("commit", "--quiet", "--no-edit")
        world.git("reset", "--quiet", "--hard", mine)
    assert theirs not in world.git("rev-list", "HEAD").split()

    refused = gw_push(world)
    assert refused.returncode == 3, refused.stderr
    assert theirs[:7] in refused.stderr
    assert on_remote(bare, "fix-parser") == theirs


def stacked_on_a_squash(world, bare: Path) -> str:
    """fix-parser stacked on parser, whose one commit main squashed; the
    parent's commit, still on fix-parser and on its remote copy."""
    world.git("switch", "--quiet", "--create", "parser")
    parent = world.commit("parser.txt", "p\n")
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("fix.txt", "w\n")
    pushed(world)
    there = other_clone(world, bare)
    (there / "parser.txt").write_text("p\n")
    world.git("add", "--", "parser.txt", at=there)
    world.git("commit", "--quiet", "-m", "parser (#1)", at=there)
    world.git("push", "--quiet", "origin", "main", at=there)
    world.git("fetch", "--quiet", "origin")
    world.commit("more.txt", "x\n")
    return parent


def test_a_raw_push_puts_a_merged_parent_back_in_the_request(world) -> None:
    bare = upstream(world)
    parent = stacked_on_a_squash(world, bare)

    p = raw_push(world)
    assert p.returncode == 0, p.stderr
    held = subprocess.run(
        [
            "git",
            "--git-dir",
            str(bare),
            "merge-base",
            "--is-ancestor",
            parent,
            "fix-parser",
        ],
    )
    assert held.returncode == 0
    in_main = subprocess.run(
        ["git", "--git-dir", str(bare), "merge-base", "--is-ancestor", parent, "main"],
    )
    assert in_main.returncode == 1


def test_a_branch_carrying_merged_commits_is_refused_even_with_replace(
    world,
) -> None:
    bare = upstream(world)
    parent = stacked_on_a_squash(world, bare)
    before = on_remote(bare, "fix-parser")

    for extra in ((), ("--replace",)):
        p = gw_push(world, "--json", *extra)
        assert p.returncode == 3, p.stderr
        assert json.loads(p.stdout)["refused"] == "merged"
        assert parent[:7] in p.stderr
        assert "gw fast-forward" in p.stderr
    assert on_remote(bare, "fix-parser") == before


def test_a_rewritten_remote_copy_with_the_same_commits_is_pushed_over(
    world,
) -> None:
    """GitHub's rewrite of a stacked branch holds the branch's own commits by
    patch-id, and the merged parent's only as main's squash."""
    bare = upstream(world)
    stacked_on_a_squash(world, bare)
    world.git("rebase", "--quiet", "--onto", "origin/main", "parser", "fix-parser")
    tip = world.git("rev-parse", "HEAD")

    p = gw_push(world, "--json")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["pushed"] == tip


def test_offline_it_refuses(world) -> None:
    upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("fix.txt", "w\n")
    p = subprocess.run(
        argv("gw push"),
        cwd=world.repo,
        capture_output=True,
        text=True,
        env=env_for(world),
    )
    assert p.returncode == 3
    assert "WORKTREES_OFFLINE" in p.stderr
    assert p.stdout == ""


def test_the_head_branch_and_a_detached_head_are_refused(world) -> None:
    bare = upstream(world)
    world.commit("main.txt", "m\n")
    assert gw_push(world).returncode == 3
    world.git("switch", "--quiet", "--detach", "HEAD")
    p = gw_push(world)
    assert p.returncode == 3
    assert "detached" in p.stderr
    assert on_remote(bare, "main") != world.git("rev-parse", "HEAD")


@pytest.mark.parametrize("branch", ["main", "trunk"])
def test_push_head_where_excepted_sends_an_unforced_push(world, branch) -> None:
    bare = upstream(world)
    if branch != "main":
        world.git("branch", "-m", branch)
        world.git("push", "origin", branch)
        world.git(
            "--git-dir", str(bare), "symbolic-ref", "HEAD", f"refs/heads/{branch}"
        )
        world.git("remote", "set-head", "origin", "--auto")
    direct(world, branch)
    tip = world.commit("main.txt", "published\n")

    refused = gw_push(world, "--replace")
    assert refused.returncode == 3, refused.stderr
    assert "--replace" in refused.stderr
    assert on_remote(bare, branch) != tip

    p = gw_push(world, "--verbose", "--json")
    assert p.returncode == 0, p.stderr
    assert "--force" not in p.stderr
    assert json.loads(p.stdout)["pushed"] == tip
    assert on_remote(bare, branch) == tip


@pytest.mark.parametrize("pushed_config", ["", "conventions:\n  except: []\n"])
def test_push_head_reads_the_exception_from_the_remote(world, pushed_config) -> None:
    """Neither the retired git config key nor an exception in the commits
    being pushed permits the push."""
    bare = upstream(world)
    if pushed_config:
        world.commit(".releasetools.yaml", pushed_config)
        world.git("push", "--quiet", "origin", "main")
    old = on_remote(bare, "main")
    world.git("config", "worktrees.pushHead", "true")
    world.commit(
        ".releasetools.yaml", "conventions:\n  except: [merge-by-pull-request]\n"
    )

    p = gw_push(world)
    assert p.returncode == 3
    assert "does not list merge-by-pull-request" in p.stderr
    assert on_remote(bare, "main") == old


@pytest.mark.parametrize("args", [(), ("--replace",)])
def test_push_head_never_rewrites_the_remote(world, args) -> None:
    bare = upstream(world)
    direct(world)
    old = world.commit("main.txt", "published\n")
    world.git("push", "origin", "main")
    world.git("commit", "--amend", "-m", "rewritten")

    p = gw_push(world, *args, "--json")
    assert p.returncode == 3, p.stderr
    assert on_remote(bare, "main") == old


def test_without_a_remote_it_refuses(world) -> None:
    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("fix.txt", "w\n")
    p = gw_push(world)
    assert p.returncode == 3
    assert "no default remote" in p.stderr


def test_ff_only_push_uses_an_unforced_refspec(world) -> None:
    bare = upstream(world)
    world.git("switch", "--quiet", "--create", "fix-parser")
    pushed(world)
    tip = world.commit("fix.txt", "w\n")

    p = gw_push(world, "--ff-only", "--verbose")
    assert p.returncode == 0, p.stderr
    assert "--force" not in p.stderr
    assert on_remote(bare, "fix-parser") == tip


def test_ff_only_rejects_replace(world) -> None:
    p = gw_push(world, "--ff-only", "--replace")
    assert p.returncode == 2
    assert "not allowed with argument" in p.stderr


def test_ff_only_refuses_a_locally_rewritten_tip(world):
    bare = upstream(world)
    world.git("switch", "-qc", "fix-parser")
    old = world.commit("feature", "first\n")
    pushed(world)
    world.git("commit", "--amend", "-m", "new subject")
    p = gw_push(world, "--ff-only", "--json")
    assert p.returncode == 3, p.stderr
    assert json.loads(p.stdout)["refused"] == "non-fast-forward"
    assert on_remote(bare, "fix-parser") == old


@pytest.mark.parametrize("branch", ["fix-parser", "main"])
def test_ff_only_race_keeps_the_concurrent_commit(world, branch):
    import shlex

    bare = upstream(world)
    if branch != "main":
        world.git("switch", "-qc", branch)
    else:
        direct(world)
    pushed(world, branch)
    world.commit("mine", "local\n")
    other = other_clone(world, bare)
    world.git("switch", branch, at=other)
    theirs = world.commit("theirs", "remote\n", at=other)
    hooks = world.root / "race-hooks"
    hooks.mkdir()
    world.git("config", "core.hooksPath", str(hooks))
    hook = hooks / "pre-push"
    hook.write_text(
        "#!/bin/sh\nunset GIT_DIR GIT_WORK_TREE\nexec git -C "
        + shlex.quote(str(other))
        + f" push origin {branch}\n"
    )
    hook.chmod(0o755)
    args = ("--ff-only",) if branch != "main" else ()
    p = gw_push(world, *args, "--json")
    assert p.returncode == 1, p.stderr
    assert on_remote(bare, branch) == theirs


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("", []),
        ("conventions:\n", []),
        ("conventions:\n  except: []\n", []),
        ("conventions:\n  except: [a, 'b'] # why\n", ["a", "b"]),
        ('conventions:\n  # why\n  except:\n    - a # why\n    - "b"\n', ["a", "b"]),
        ("conventions:\n  other:\n    - x\n  except:\n    - a\nrelease:\n", ["a"]),
        ("conventions:\n  except:\n    - a\n  other:\n    - x\n", ["a"]),
        ("release:\n  conventions:\n    except: [a]\n", []),
        ("conventions:\n  nested:\n    except: [a]\n", []),
        ("# conventions:\n#   except: [a]\n", []),
        ("projects:\n  - path: ./\n    except: [a]\n", []),
    ],
)
def test_exceptions_are_the_top_level_list_alone(text, names) -> None:
    assert releasetools.exceptions(text) == names


@pytest.mark.parametrize(
    "text",
    [
        "conventions: {except: [a]}\n",
        "conventions:\n\texcept: [a]\n",
        "conventions:\n  except: a\n",
        "conventions:\n  except: [a,\n    b]\n",
        "conventions:\n  except:\n    a\n",
        "conventions:\n  except:\n  - a\n",
    ],
)
def test_an_exception_list_it_cannot_read_is_refused(text) -> None:
    with pytest.raises(Refused, match=r"\.releasetools\.yaml line \d"):
        releasetools.exceptions(text)


@pytest.mark.parametrize("args", [(), ("--ff-only",)])
def test_push_to_another_name_preserves_tracking(world, args) -> None:
    bare = upstream(world)
    world.git("switch", "-c", "local")
    first = world.commit("file", "first")
    pushed(world, "local")
    created = gw_push(world, "--to", "review/topic", *args)
    assert created.returncode == 0, created.stderr
    assert "local to origin/review/topic" in created.stdout
    assert on_remote(bare, "review/topic") == first
    second = world.commit("file", "second")
    updated = gw_push(world, "--to", "review/topic", *args, "--json")
    assert updated.returncode == 0, updated.stderr
    result = json.loads(updated.stdout)
    assert (result["branch"], result["destination"]) == ("local", "review/topic")
    assert (result["previous"], result["pushed"]) == (first, second)
    assert on_remote(bare, "review/topic") == second
    assert on_remote(bare, "local") == first
    assert world.git("rev-parse", "--abbrev-ref", "@{u}") == "origin/local"


def test_push_to_checks_remote_work_and_leases_the_destination(world) -> None:
    bare = upstream(world)
    world.git("switch", "-c", "review")
    old = world.commit("other", "other")
    pushed(world, "review")
    world.git("switch", "-c", "local", "main")
    tip = world.commit("file", "new")
    refused = gw_push(world, "--to", "review", "--json")
    assert refused.returncode == 3
    assert json.loads(refused.stdout)["refused"] == "remote-only"
    assert "origin/review" in refused.stderr
    assert "gw push --to review --replace" in refused.stderr
    assert on_remote(bare, "review") == old
    replaced = gw_push(world, "--to", "review", "--replace")
    assert replaced.returncode == 0, replaced.stderr
    assert on_remote(bare, "review") == tip
    assert not on_remote(bare, "local")


def test_push_to_protects_the_remote_head(world) -> None:
    bare = upstream(world)
    old = on_remote(bare, "main")
    world.git("switch", "-c", "local")
    world.commit("file", "new")
    refused = gw_push(world, "--to", "main")
    assert refused.returncode == 3
    assert "head branch" in refused.stderr
    assert on_remote(bare, "main") == old


@pytest.mark.parametrize("name", ["", "HEAD", "refs/heads/topic", "a:b", "@{-1}"])
def test_push_to_requires_a_literal_branch_name(world, name) -> None:
    upstream(world)
    world.git("switch", "-c", "local")
    result = gw_push(world, "--to", name)
    assert result.returncode == 3, result.stderr
    assert "invalid destination branch" in result.stderr


def test_push_to_cannot_publish_a_tag(world) -> None:
    assert gw_push(world, "--to", "topic", "--tag", "v1").returncode == 2
