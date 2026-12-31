"""Listing, navigation and the root command guide."""

import json
import os

import pytest
from conftest import env_for
from test_cli import run
from test_shims import SHORTCUTS, _drive, _fake


@pytest.mark.parametrize("suffix", [(), ("--table",), ("--json",)])
def test_listing_returns_all_matches_without_a_terminal(world, suffix):
    targets = [world.worktree(name) for name in ("fix-one", "fix-two")]
    p = run(world, "gw", "list", "fix", *suffix)
    assert p.returncode == 0, p.stderr
    if "--json" in suffix:
        payload = json.loads(p.stdout)
        assert set(payload) == {"head", "lastSync", "worktrees"}
        assert [row["branch"] for row in payload["worktrees"]] == ["fix-one", "fix-two"]
    else:
        assert "WORKTREE" in p.stdout
        assert all(str(path) in p.stdout for path in targets)
    assert "which?" not in p.stderr


def test_listing_without_a_query_lists_the_main_checkout(world):
    p = run(world, "gw", "list")
    assert p.returncode == 0, p.stderr
    assert "WORKTREE" in p.stdout and str(world.repo) in p.stdout
    assert "VERDICT" not in p.stdout


def test_bare_gw_prints_the_guide_and_lists_nothing(world):
    world.worktree("topic")
    p = run(world, "gw")
    assert p.returncode == 0, p.stderr
    assert "COMMAND" in p.stdout and "gw list (l) [QUERY]" in p.stdout
    assert "WORKTREE" not in p.stdout and "topic" not in p.stdout


@pytest.mark.parametrize("name", ["ls", "help", "h", "topic", "--json"])
def test_a_word_that_is_not_a_command_is_a_usage_error(world, name):
    world.worktree(name.lstrip("-"))
    p = run(world, "gw", name)
    assert p.returncode == 2
    assert not p.stdout
    assert f"gw list {name}" in p.stderr


def test_a_worktree_named_like_a_shorthand_is_reached_through_list(world):
    """`gw p` is prune; the worktree named p is `gw list p`."""
    target = world.worktree("p")
    p = run(world, "gw", "list", "p", "--json")
    assert p.returncode == 0, p.stderr
    assert [row["path"] for row in json.loads(p.stdout)["worktrees"]] == [str(target)]
    p = run(world, "gw", "p", "--json")
    assert p.returncode == 0, p.stderr
    assert "verdicts" in json.loads(p.stdout)


@pytest.mark.parametrize("flag", ["--yes", "--dry-run", "--delete", "--only"])
def test_listing_rejects_pruning_flags(world, flag):
    p = run(world, "gw", "list", flag)
    assert p.returncode == 2
    assert "unrecognized arguments" in p.stderr


@pytest.mark.parametrize("entry", ["gw", "main"])
@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_root_help_prints_the_full_guide_outside_a_repository(world, entry, flag):
    p = run(world, entry, flag, at=world.root)
    assert p.returncode == 0, p.stderr
    assert "COMMAND" in p.stdout and "DOES" in p.stdout
    assert "gw list is the default" not in p.stdout
    assert "gw list (l) [QUERY]" in p.stdout
    assert "gwpa!" in p.stdout and "gwl" in p.stdout
    assert "gwh" in p.stdout and "gw aliases" in p.stdout
    assert "gw help" not in p.stdout


@pytest.mark.parametrize("shell", ["fish", "zsh"])
def test_gwh_lists_every_shortcut_in_groups_outside_git(world, shell):
    p, cwd = _drive(shell, world.cli_bin, ["gwh"], world.root, env_for(world))
    assert p.returncode == 0, p.stderr
    expected = run(world, "gw", "aliases", at=world.root)
    assert p.stdout.decode() == expected.stdout
    assert cwd == os.fsencode(world.root.resolve())
    assert b"\x1b" not in p.stdout
    lines = expected.stdout.splitlines()
    assert max(map(len, lines)) <= 80
    assert [s for s in lines if s and not s.startswith(" ")] == [
        "WORKTREES",
        "BRANCHES",
        "SYNC AND PUSH",
        "CLEANUP",
        "PR QUEUE",
        "HELP",
    ]
    rows = [s.split() for s in lines if s.startswith(" ")]
    assert sorted(row[0] for row in rows) == sorted(SHORTCUTS)
    for name, *words in rows:
        expansion = SHORTCUTS[name]
        assert words[: len(expansion)] == expansion
        assert words[len(expansion) :]
    assert "queue a PR for merging" in expected.stdout


@pytest.mark.parametrize("shell", ["fish", "zsh"])
@pytest.mark.parametrize(
    "words,answer",
    [
        (["list"], b"topic\r"),
        (["list", "topic"], b""),
        (["list", "topic", "--"], b""),
        (["l", "topic"], b""),
    ],
)
def test_terminal_listing_changes_directory(world, shell, words, answer):
    target = world.worktree("topic")
    p, cwd = _drive(
        shell,
        world.cli_bin,
        ["gw", *words],
        world.repo,
        env_for(world),
        answer=answer,
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout == b""
    assert cwd == os.fsencode(target.resolve())


@pytest.mark.parametrize("shell", ["fish", "zsh"])
@pytest.mark.parametrize(
    "words",
    [["list", "topic"], ["list", "topic", "--json"], ["list", "topic", "--table"]],
)
def test_nonterminal_listing_keeps_the_callers_directory(world, shell, words):
    target = world.worktree("topic")
    p, cwd = _drive(shell, world.cli_bin, ["gw", *words], world.repo, env_for(world))
    assert p.returncode == 0, p.stderr
    assert os.fsencode(target) in p.stdout
    assert p.stdout != os.fsencode(target) + b"\n"
    assert cwd == os.fsencode(world.repo.resolve())


def test_explicit_list_help_lists_its_flags_outside_a_repository(world):
    p = run(world, "gw", "list", "-h", at=world.root)
    assert p.returncode == 0, p.stderr
    assert "--table" in p.stderr and "--json" in p.stderr
    assert "--delete" not in p.stderr


@pytest.mark.parametrize("shell", ["fish", "zsh"])
@pytest.mark.parametrize(
    "words",
    [[], ["--help"], ["list", "--json"], ["list", "--table"]],
)
def test_terminal_metadata_never_treats_directory_text_as_a_destination(
    tmp_path, shell, words
):
    target = tmp_path / "existing\n"
    target.mkdir()
    payload = os.fsencode(target) + b"\n"
    bin_dir = _fake(tmp_path, payload, complete=True)
    p, cwd = _drive(shell, bin_dir, ["gw", *words], tmp_path, answer=b"")
    assert p.returncode == 0, p.stderr
    assert p.stdout == payload
    assert cwd == os.fsencode(tmp_path.resolve())


@pytest.mark.parametrize(
    "args",
    [
        ["-h"],
        ["--help"],
        ["list", "--help"],
        ["prune", "--help"],
        ["branch", "status", "--help"],
    ],
)
def test_help_never_runs_repository_or_forge_commands(world, network, args):
    from test_branches import cli

    p = cli(world, *args, env=network.env())
    assert p.returncode == 0, p.stderr
    assert not network.calls()


@pytest.mark.parametrize("shell", ["fish", "zsh"])
@pytest.mark.parametrize("words", [["list"], ["list", "main"]])
def test_terminal_list_selects_sole_main(world, shell, words):
    subdirectory = world.repo / "nested"
    subdirectory.mkdir()
    query = "main" in words
    p, cwd = _drive(
        shell,
        world.cli_bin,
        ["gw", *words],
        subdirectory,
        env_for(world),
        answer=b"" if query else b"\r",
    )
    assert p.returncode == 0, p.stderr
    assert p.stdout == b""
    assert cwd == os.fsencode(world.repo.resolve())
    if query:
        assert b"which?" not in p.stderr
    else:
        assert b"which?" in p.stderr
        assert b"esc to cancel" in p.stderr
        assert os.fsencode(world.repo) in p.stderr


@pytest.mark.parametrize("shell", ["fish", "zsh"])
@pytest.mark.parametrize("words", [["list", "--json"], ["list", "--table"]])
def test_terminal_metadata_preserves_subdirectory_in_sole_main(world, shell, words):
    subdirectory = world.repo / "nested"
    subdirectory.mkdir()
    p, cwd = _drive(
        shell,
        world.cli_bin,
        ["gw", *words],
        subdirectory,
        env_for(world),
        answer=b"",
    )
    assert p.returncode == 0, p.stderr
    assert os.fsencode(world.repo) in p.stdout
    assert b"which?" not in p.stderr
    assert cwd == os.fsencode(subdirectory.resolve())
