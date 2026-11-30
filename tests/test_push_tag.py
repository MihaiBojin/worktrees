"""Explicit tag publication against real repositories and Git hooks."""

from __future__ import annotations

import json
import shlex
import shutil

import pytest
from conftest import online
from test_push import gw_push, on_remote, upstream

TAG = "release/v0.10.1"
REF = "refs/tags/" + TAG


def hook(world, name: str, body: str) -> None:
    path = world.repo / ".git" / "hooks" / name
    path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
    path.chmod(0o755)


@pytest.mark.parametrize("annotated", [False, True])
@pytest.mark.parametrize("detached", [False, True])
def test_tag_push_preserves_the_object_and_sends_no_branch(world, annotated, detached):
    bare = upstream(world)
    previous = world.git("rev-parse", "HEAD")
    tip = world.commit("release.txt")
    if detached:
        world.git("switch", "--detach", "--quiet")
    world.git("tag", *(["-a", "-m", "release"] if annotated else []), TAG)
    world.git("tag", "-a", "-m", "unrelated", "other-tag")
    world.git("config", "push.followTags", "true")
    oid = world.git("rev-parse", REF)

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["tag"] == TAG
    assert data["object"] == oid
    assert data["pushed"] == oid
    assert data["previous"] == ""
    assert data["refused"] == ""
    assert data["remote"] == "origin"
    assert on_remote(bare, REF) == oid
    assert on_remote(bare, "refs/heads/main") == previous
    assert not on_remote(bare, "refs/tags/other-tag")
    assert world.git("rev-parse", "HEAD") == tip
    assert "branch" not in data
    assert {"head", "lastSync", "destination"} <= data.keys()


def test_an_identical_remote_tag_succeeds_without_pushing(world):
    bare = upstream(world)
    world.git("tag", "-a", "-m", "release", TAG)
    oid = world.git("rev-parse", REF)
    world.git("push", "origin", REF)
    hook(world, "pre-push", "exit 1")

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert (data["pushed"], data["previous"], data["object"]) == ("", oid, oid)
    assert on_remote(bare, REF) == oid


def test_same_commit_does_not_make_different_tag_objects_equal(world):
    bare = upstream(world)
    tip = world.git("rev-parse", "HEAD")
    world.git("tag", TAG)
    world.git("push", "origin", REF)
    world.git("tag", "-f", "-a", "-m", "signed release replacement", TAG)
    local = world.git("rev-parse", REF)

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 3, result.stderr
    data = json.loads(result.stdout)
    assert data["refused"] == "tag-conflict"
    assert data["object"] == local
    assert data["previous"] == tip
    assert on_remote(bare, REF) == tip
    assert world.git("rev-parse", REF) == local


@pytest.mark.parametrize(
    "name", ["missing", "", "v*", "v1:refs/heads/main", "+v1", "v1^{commit}"]
)
def test_invalid_or_missing_tag_never_publishes(world, name):
    bare = upstream(world)
    before = world.git("for-each-ref", at=bare)

    result = gw_push(world, "--tag", name, "--json")

    assert result.returncode == 3, result.stderr
    assert world.git("for-each-ref", at=bare) == before


@pytest.mark.parametrize("flag", ["--replace", "--ff-only"])
def test_tag_mode_rejects_branch_push_modes(world, flag):
    bare = upstream(world)
    world.git("tag", TAG)

    result = gw_push(world, "--tag", TAG, flag)

    assert result.returncode == 2
    assert not on_remote(bare, REF)


def test_tag_push_uses_the_push_destination_for_inspection(world):
    fetched = upstream(world)
    published = world.root / "published=release.git"
    world.git("init", "--quiet", "--bare", str(published))
    world.git("config", "remote.origin.pushurl", str(published))
    world.git("tag", "-a", "-m", "release", TAG)
    oid = world.git("rev-parse", REF)

    result = gw_push(world, "--tag", TAG, "--json")
    again = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 0, result.stderr
    assert again.returncode == 0, again.stderr
    assert json.loads(again.stdout)["previous"] == oid
    assert on_remote(published, REF) == oid
    assert not on_remote(fetched, REF)


@pytest.mark.parametrize("setting", ["mirror", "multiple"])
def test_ambiguous_or_mirror_tag_push_refuses_before_publication(world, setting):
    bare = upstream(world)
    other = world.root / "other.git"
    world.git("init", "--quiet", "--bare", str(other))
    if setting == "mirror":
        world.git("config", "remote.origin.mirror", "true")
    else:
        world.git("config", "--add", "remote.origin.pushurl", str(bare))
        world.git("config", "--add", "remote.origin.pushurl", str(other))
    world.git("tag", TAG)

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 3, result.stderr
    assert not on_remote(bare, REF)
    assert not on_remote(other, REF)


def test_a_local_tag_change_in_a_hook_does_not_change_the_sent_object(world):
    bare = upstream(world)
    world.git("tag", "-a", "-m", "release", TAG)
    oid = world.git("rev-parse", REF)
    later = world.commit("later.txt")
    hook(world, "pre-push", f"git update-ref {REF} {later}")

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 0, result.stderr
    assert on_remote(bare, REF) == oid
    assert json.loads(result.stdout)["object"] == oid
    assert world.git("rev-parse", REF) == later


def test_a_concurrent_remote_tag_is_not_overwritten(world):
    bare = upstream(world)
    previous = world.git("rev-parse", "HEAD")
    world.commit("release.txt")
    world.git("tag", "-a", "-m", "release", TAG)
    hook(
        world,
        "pre-push",
        f"git --git-dir={shlex.quote(str(bare))} update-ref {REF} {previous}",
    )

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 1, result.stderr
    assert on_remote(bare, REF) == previous
    assert json.loads(result.stdout)["pushed"] == ""


def test_a_rejecting_hook_leaves_the_tag_local(world):
    bare = upstream(world)
    world.git("tag", TAG)
    hook(world, "pre-push", "exit 1")

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 1
    assert not on_remote(bare, REF)


def test_symbolic_tag_refs_are_refused(world):
    bare = upstream(world)
    world.git("symbolic-ref", REF, "refs/heads/main")

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 3, result.stderr
    assert not on_remote(bare, REF)


def test_tag_push_refuses_offline(world):
    bare = upstream(world)
    world.git("tag", TAG)

    result = gw_push(world, "--tag", TAG, WORKTREES_OFFLINE="1")

    assert result.returncode == 3
    assert "WORKTREES_OFFLINE" in result.stderr
    assert not on_remote(bare, REF)


def test_a_post_receive_change_is_reported_as_unconfirmed(world):
    bare = upstream(world)
    previous = world.git("rev-parse", "HEAD")
    world.commit("release.txt")
    world.git("tag", TAG)
    script = bare / "hooks" / "post-receive"
    script.write_text(f"#!/bin/sh\ngit update-ref {REF} {previous}\n")
    script.chmod(0o755)

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 1, result.stderr
    assert json.loads(result.stdout)["refused"] == "publication-unconfirmed"
    assert json.loads(result.stdout)["pushed"] == ""
    assert "may have been published" in result.stderr
    assert on_remote(bare, REF) == previous


@pytest.mark.parametrize(
    "failure", ["route-change", "url-rewrite", "offline-after-push"]
)
def test_tag_destination_is_pinned_and_publication_is_verified(world, failure):
    bare = upstream(world)
    other = world.root / "other.git"
    world.git("init", "--quiet", "--bare", str(other))
    world.git("tag", "-a", "-m", "release", TAG)
    oid = world.git("rev-parse", REF)
    tools = world.root / "tools"
    tools.mkdir()
    git_path = shutil.which("git")
    assert git_path
    real_git = shlex.quote(git_path)
    marker = shlex.quote(str(world.root / "inspected"))
    if failure == "route-change":
        after_read = (
            f"{real_git} config remote.origin.pushurl {shlex.quote(str(other))}\n"
            f"{real_git} config remote.origin.mirror true\n"
            f"{real_git} config remote.origin.url {shlex.quote(str(other))}\n"
        )
    elif failure == "url-rewrite":
        after_read = (
            f"{real_git} config {shlex.quote('url.' + str(other) + '.insteadOf')} "
            f"{shlex.quote(str(bare))}\n"
        )
    else:
        after_read = ""
    wrapper = tools / "git"
    wrapper.write_text(
        "#!/bin/sh\nset -eu\n"
        'case " $* " in *" ls-remote --refs "*)\n'
        + (
            f"  test ! -e {marker} || exit 128\n"
            if failure == "offline-after-push"
            else ""
        )
        + f'  {real_git} "$@"\n'
        + after_read
        + f"  touch {marker}\n  exit 0;;\nesac\n"
        + f'exec {real_git} "$@"\n'
    )
    wrapper.chmod(0o755)

    result = gw_push(
        world, "--tag", TAG, "--json", PATH=f"{tools}:{online(world)['PATH']}"
    )

    data = json.loads(result.stdout)
    assert on_remote(bare, REF) == oid
    assert not on_remote(other, REF)
    assert data["destination"] == str(bare)
    if failure in ("route-change", "url-rewrite"):
        assert result.returncode == 0, result.stderr
        assert data["pushed"] == oid
    else:
        assert result.returncode == 1, result.stderr
        assert data["refused"] == "publication-unconfirmed"
        assert not data["pushed"]


def test_push_tag_uses_default_remote_and_keeps_hook_arguments(world):
    bare = upstream(world)
    world.git("remote", "rename", "origin", "publish")
    world.git("remote", "add", "unused", str(world.root / "missing.git"))
    world.git("config", "checkout.defaultRemote", "publish")
    world.git("tag", TAG)
    world.git("config", "remote.publish.push", "refs/heads/*:refs/heads/*")
    world.git("config", "push.recurseSubmodules", "on-demand")
    record = world.root / "hook-args"
    hook(world, "pre-push", 'printf "%s\n" "$@" > ' + shlex.quote(str(record)))
    (world.repo / "dirty.txt").write_text("uncommitted\n")

    result = gw_push(world, "--tag", TAG)

    assert result.returncode == 0, result.stderr
    assert f"pushed {TAG} to publish" in result.stdout
    assert record.read_text().splitlines() == ["publish", str(bare)]
    assert (world.repo / "dirty.txt").read_text() == "uncommitted\n"
    assert on_remote(bare, REF) == world.git("rev-parse", REF)


def test_a_branch_named_after_the_object_cannot_change_the_sent_tag(world):
    bare = upstream(world)
    world.git("tag", "-a", "-m", "release", TAG)
    oid = world.git("rev-parse", REF)
    later = world.commit("later.txt")
    world.git("branch", oid, later)

    result = gw_push(world, "--tag", TAG, "--json")

    assert result.returncode == 0, result.stderr
    assert on_remote(bare, REF) == oid
    assert json.loads(result.stdout)["pushed"] == oid


@pytest.mark.parametrize("verification", [True, False])
def test_a_transport_error_after_publication_reports_the_published_object(
    world, verification
):
    bare = upstream(world)
    world.git("tag", TAG)
    oid = world.git("rev-parse", REF)
    tools = world.root / "tools"
    tools.mkdir()
    git_path = shutil.which("git")
    assert git_path
    real_git = shlex.quote(git_path)
    marker = shlex.quote(str(world.root / "sent"))
    wrapper = tools / "git"
    wrapper.write_text(
        "#!/bin/sh\nset -eu\n"
        + (
            'case " $* " in *" ls-remote --refs "*)\n'
            f"  test ! -e {marker} || exit 128;;\nesac\n"
            if not verification
            else ""
        )
        + 'case " $* " in *" push --porcelain "*)\n'
        + f'  {real_git} "$@"\n'
        + f"  touch {marker}\n"
        + '  echo "transport failed after sending" >&2\n  exit 128;;\nesac\n'
        + f'exec {real_git} "$@"\n'
    )
    wrapper.chmod(0o755)

    result = gw_push(
        world, "--tag", TAG, "--json", PATH=f"{tools}:{online(world)['PATH']}"
    )

    assert result.returncode == 1, result.stderr
    assert on_remote(bare, REF) == oid
    data = json.loads(result.stdout)
    if verification:
        assert data["pushed"] == oid
        assert "tag published" in result.stderr
    else:
        assert not data["pushed"]
        assert data["refused"].startswith("publication-unconfirmed")
        assert "may have been published" in result.stderr
    assert "transport failed after sending" in result.stderr
