"""Merge updates preserve the commits a review already holds."""

import json
import subprocess

import pytest
from conftest import argv, online
from test_fast_forward import open_stack, stale
from test_push import other_clone, upstream


def update(world, *flags, network=None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv("gw update", "--json", *flags),
        cwd=world.repo,
        env=network.env() if network else online(world),
        capture_output=True,
        text=True,
    )


def diverge(world, *, conflict=False, incoming="main-file") -> tuple[str, str]:
    bare = upstream(world)
    world.git("switch", "-qc", "review")
    before = world.commit("change", "review\n")
    other = other_clone(world, bare)
    (other / incoming).parent.mkdir(parents=True, exist_ok=True)
    target = world.commit("change" if conflict else incoming, "main\n", at=other)
    world.git("push", "origin", "main", at=other)
    return before, target


def test_merge_preserves_review_commits(world):
    before, target = diverge(world)
    p = update(world)
    assert p.returncode == 0, p.stderr
    assert world.git("rev-parse", "HEAD^1") == before
    assert world.git("rev-parse", "HEAD^2") == target


@pytest.mark.parametrize("finish", ["--abort", "--continue"])
def test_conflict_keeps_the_pre_update_commit(world, finish):
    before, target = diverge(world, conflict=True)
    p = update(world)
    assert p.returncode == 1, p.stderr
    result = json.loads(p.stdout)
    assert (result["operation"], result["paths"]) == ("merge", ["change"])
    if finish == "--continue":
        (world.repo / "change").write_text("both\n")
        world.git("add", "change")
    p = update(world, finish)
    assert p.returncode == 0, p.stderr
    if finish == "--abort":
        assert world.git("rev-parse", "HEAD") == before
    else:
        assert world.git("rev-parse", "HEAD^1") == before
        assert world.git("rev-parse", "HEAD^2") == target


def test_dirty_checkout_refused(world):
    before, _ = diverge(world)
    (world.repo / "untracked").touch()
    p = update(world)
    assert p.returncode == 3 and "clean" in p.stderr
    assert world.git("rev-parse", "HEAD") == before


def test_open_parent_uses_fetched_tip(world, network):
    open_stack(world, network)
    remote = world.git("rev-parse", "parent")
    world.git("update-ref", "refs/remotes/origin/parent", remote)
    world.git("update-ref", "refs/remotes/origin/child", "child")
    world.git("branch", "-f", "parent", "main")
    before = world.git("rev-parse", "HEAD")
    p = update(world, network=network)
    assert p.returncode == 0, p.stderr
    assert world.git("rev-parse", "HEAD^1") == before
    assert world.git("rev-parse", "HEAD^2") == remote


def test_squashed_parent_refuses_history_rewrite(world, network):
    stale(world, network)
    before = world.git("rev-parse", "HEAD")
    p = update(world, network=network)
    assert p.returncode == 3, p.stderr
    assert "squash" in p.stderr
    assert world.git("rev-parse", "HEAD") == before


def test_existing_rebase_is_left_in_progress(world):
    before, _ = diverge(world, conflict=True)
    world.git("fetch", "origin")
    p = subprocess.run(
        ["git", "rebase", "origin/main"], cwd=world.repo, capture_output=True
    )
    assert p.returncode == 1
    stopped = world.git("rev-parse", "REBASE_HEAD")
    for flags in ((), ("--continue",), ("--abort",)):
        assert update(world, *flags).returncode == 3
        assert world.git("rev-parse", "REBASE_HEAD") == stopped
    world.git("rebase", "--abort")
    assert world.git("rev-parse", "HEAD") == before


def test_an_independent_merge_of_the_same_target_is_left_alone(world):
    diverge(world, conflict=True)
    assert update(world).returncode == 1
    world.git("merge", "--abort")
    p = subprocess.run(
        ["git", "merge", "origin/main"], cwd=world.repo, capture_output=True
    )
    assert p.returncode == 1
    for flags in ((), ("--continue",), ("--abort",)):
        assert update(world, *flags).returncode == 3
        assert world.git("rev-parse", "MERGE_HEAD") == world.git(
            "rev-parse", "origin/main"
        )


def test_remote_divergence_refuses_before_merging(world):
    before, _ = diverge(world)
    world.git("fetch", "origin")
    world.git("push", "origin", "origin/main:refs/heads/review")
    p = update(world)
    assert p.returncode == 3
    assert "diverged" in p.stderr
    assert world.git("rev-parse", "HEAD") == before


def test_finished_parent_with_preserved_history_retargets(world, network):
    from test_fast_forward import NO_STACK, forge_writes, merged_row, open_row

    open_stack(world, network)
    child = world.git("rev-parse", "child")
    parent = world.git("rev-parse", "parent")
    for name, tip in (("child", child), ("parent", parent), ("main", parent)):
        world.git("update-ref", f"refs/remotes/origin/{name}", tip)
    network.answer(
        {
            "child": [open_row("child", child, "parent", 19)],
            "parent": [merged_row("parent", parent, parent)],
            "$api": NO_STACK,
        }
    )
    p = update(world, network=network)
    assert p.returncode == 0, p.stderr
    assert world.git("rev-parse", "HEAD^1") == child
    assert world.git("rev-parse", "HEAD^2") == parent
    assert any("edit" in call and "main" in call for call in forge_writes(network))


def test_forge_read_failure_leaves_the_branch_untouched(world, network):
    open_stack(world, network)
    before = world.git("rev-parse", "HEAD")
    p = subprocess.run(
        argv("gw update", "--json"),
        cwd=world.repo,
        env=network.env(WT_FORGE_CODE="1"),
        capture_output=True,
        text=True,
    )
    assert p.returncode == 3 and "could not verify" in p.stderr
    assert world.git("rev-parse", "HEAD") == before


def configure_signing(world) -> None:
    import shutil

    keygen = shutil.which("ssh-keygen")
    if not keygen:
        pytest.skip("the Git SSH signing backend needs ssh-keygen")
    key = world.root / "test-signing-key"
    subprocess.run(
        [keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True
    )
    world.git("config", "gpg.format", "ssh")
    world.git("config", "user.signingkey", str(key))
    world.git("config", "commit.gpgsign", "true")


@pytest.mark.parametrize("conflict", [True, False])
def test_the_configured_signing_key_signs_the_merge(world, conflict):
    diverge(world, conflict=conflict)
    configure_signing(world)
    p = update(world)
    if conflict:
        assert p.returncode == 1, p.stderr
        (world.repo / "change").write_text("resolved\n")
        world.git("add", "change")
        p = update(world, "--continue")
    assert p.returncode == 0, p.stderr
    assert "gpgsig -----BEGIN SSH SIGNATURE-----" in world.git("cat-file", "-p", "HEAD")


def test_target_cannot_overwrite_an_ignored_file(world):
    before, _ = diverge(world)
    exclude = world.repo / ".git" / "info" / "exclude"
    exclude.write_text("main-file\n")
    ignored = world.repo / "main-file"
    ignored.write_text("local settings\n")
    p = update(world)
    assert p.returncode == 3, p.stderr
    assert ignored.read_text() == "local settings\n"
    assert world.git("rev-parse", "HEAD") == before


def test_retargeted_child_keeps_its_history_after_a_squash(world, network):
    from test_fast_forward import open_row

    stale(world, network)
    child = world.git("rev-parse", "child")
    network.answer({"child": [open_row("child", child, "main", 19)]})
    p = update(world, network=network)
    assert p.returncode == 3, p.stderr
    assert "already merged" in p.stderr
    assert world.git("rev-parse", "HEAD") == child


def test_fetch_uses_current_target_when_the_clone_tracks_only_the_review(world):
    before, target = diverge(world)
    world.git("push", "origin", "review")
    world.git(
        "config",
        "--replace-all",
        "remote.origin.fetch",
        "+refs/heads/review:refs/remotes/origin/review",
    )
    p = update(world)
    assert p.returncode == 0, p.stderr
    assert world.git("rev-parse", "HEAD^1") == before
    assert world.git("rev-parse", "HEAD^2") == target


def test_merge_started_during_fetch_stays_with_its_owner(world, monkeypatch):
    from worktrees import update as command
    from worktrees.errors import Refused

    diverge(world, conflict=True)
    monkeypatch.delenv("WORKTREES_OFFLINE", raising=False)
    target = command._target

    def concurrent_merge(*args):
        sha = target(*args)
        run = subprocess.run(["git", "merge", sha], cwd=world.repo, capture_output=True)
        assert run.returncode == 1
        return sha

    monkeypatch.setattr(command, "_target", concurrent_merge)
    with pytest.raises(Refused, match="checkout changed"):
        command.update(None)
    assert update(world, "--abort").returncode == 3
    assert world.git("rev-parse", "MERGE_HEAD") == world.git("rev-parse", "origin/main")


@pytest.mark.parametrize(
    ("incoming", "precious"),
    [("BUILD.LOG", "build.log"), ("BUILD/file", "build"), ("BUILD", "build/file")],
)
def test_case_alias_preserves_ignored_data(world, incoming, precious):
    probe = world.root / "case-probe"
    probe.touch()
    if not (world.root / "CASE-PROBE").exists():
        pytest.skip("requires a case-insensitive filesystem")
    before, _ = diverge(world, incoming=incoming)
    ignored = world.repo / precious
    ignored.parent.mkdir(exist_ok=True)
    ignored.write_text("precious\n")
    (world.repo / ".git/info/exclude").write_text(precious + "\n")
    p = update(world)
    assert p.returncode == 3, p.stderr
    assert ignored.read_text() == "precious\n"
    assert world.git("rev-parse", "HEAD") == before


@pytest.mark.parametrize("finish", ["--continue", "--abort"])
def test_signing_failure_leaves_an_owned_merge(world, finish):
    before, target = diverge(world)
    configure_signing(world)
    world.git("config", "gpg.ssh.program", "/usr/bin/false")
    p = update(world)
    assert p.returncode != 0 and "failed to write commit object" in p.stderr
    assert world.git("rev-parse", "MERGE_HEAD") == target
    world.git("config", "--unset", "gpg.ssh.program")
    p = update(world, finish)
    assert p.returncode == 0, p.stderr
    if finish == "--abort":
        assert world.git("rev-parse", "HEAD") == before
    else:
        assert world.git("rev-parse", "HEAD^1") == before
        assert world.git("rev-parse", "HEAD^2") == target
        assert "gpgsig -----BEGIN SSH SIGNATURE-----" in world.git(
            "cat-file", "-p", "HEAD"
        )


def test_maintained_target_without_a_review_uses_its_fetched_tip(world, network):
    from test_fast_forward import open_row

    open_stack(world, network)
    child = world.git("rev-parse", "child")
    target = world.git("rev-parse", "parent")
    world.git("update-ref", "refs/remotes/origin/release", target)
    world.git("update-ref", "refs/remotes/origin/child", child)
    network.answer({"child": [open_row("child", child, "release", 19)], "release": []})
    p = update(world, network=network)
    assert p.returncode == 0, p.stderr
    assert world.git("rev-parse", "HEAD^1") == child
    assert world.git("rev-parse", "HEAD^2") == target
