"""The agent plugin in `plugin/`: its manifests agree, no skill pre-approves
a command that changes something it should ask about, and the jq filters the
prune skill runs read the JSON `gwp` and `gwbs` print."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import argv, env_for, online

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin"
SKILL = PLUGIN / "skills" / "prune" / "SKILL.md"
SKILLS = sorted(PLUGIN.glob("skills/*/SKILL.md"))

# The fields the Agent Plugins v1 manifest names, in the order
# releasetools/agent-plugins writes them.
PORTABLE = (
    "name",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
)
SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"


def _manifest(relative: str) -> dict:
    return json.loads((PLUGIN / relative).read_text())


def test_the_two_client_manifests_describe_one_plugin() -> None:
    claude = _manifest(".claude-plugin/plugin.json")
    codex = _manifest(".codex-plugin/plugin.json")
    assert {k: claude[k] for k in PORTABLE} == {k: codex[k] for k in PORTABLE}
    assert codex["skills"] == "./skills/"
    assert not (PLUGIN / "commands").exists()


def test_the_portable_manifest_includes_the_codex_hook_source() -> None:
    """Byte for byte what agent-plugins' sync writes, which its validator
    compares."""
    claude = _manifest(".claude-plugin/plugin.json")
    codex = _manifest(".codex-plugin/plugin.json")
    wanted = {
        "$schema": SCHEMA,
        **{k: claude[k] for k in PORTABLE},
        "extensions": {"com.openai": {"hooks": codex["hooks"]}},
    }
    text = (PLUGIN / "plugin.json").read_text()
    assert text == json.dumps(wanted, indent=2, ensure_ascii=False) + "\n"


def test_this_repository_is_a_marketplace_of_the_one_plugin() -> None:
    """`worktrees@worktrees`, from `./plugin`, in both clients. Neither entry
    names a version, so the release bump has nothing to stamp here."""
    claude = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text())
    codex = json.loads((ROOT / ".agents" / "plugins" / "marketplace.json").read_text())
    # `mihaibojin` is agent-plugins' name, and a client holds one of a name.
    assert claude["name"] == codex["name"] == "worktrees"
    (ours,) = claude["plugins"]
    (theirs,) = codex["plugins"]
    assert ours == {
        "name": "worktrees",
        "source": "./plugin",
        "description": _manifest(".claude-plugin/plugin.json")["description"],
    }
    assert theirs["name"] == "worktrees"
    assert theirs["source"] == {"source": "local", "path": "./plugin"}


def _frontmatter(path: Path) -> str:
    return path.read_text().split("---")[1]


def _tools(path: Path) -> list[str]:
    return re.findall(r"^  - (.+)$", _frontmatter(path), re.M)


@pytest.mark.parametrize("path", sorted(PLUGIN.glob("skills/**/*.md")))
def test_skill_bodies_have_no_positional_substitutions(path: Path) -> None:
    text = path.read_text()
    body = text.split("---", 2)[-1] if text.startswith("---\n") else text
    assert not re.search(r"\$\d", body), path


# What a skill runs only with the user's say-so, or the harness's: removal,
# merging, pushing, rerunning CI, moving a checkout. `gw sync` and
# `gw branch create` are pre-approved; neither loses work.
MUTATIONS = (
    "gw prune --yes",
    "gw p --yes",
    "gw remove x --yes",
    "command gw remove x --yes",
    "gw branch prune x --yes",
    "command gw branch prune x --yes",
    "gw add x",
    "command gw add x",
    "gw fast-forward --json",
    "command gw fast-forward --json",
    "gw merge 1 --match-head-commit x",
    "gw merge-ready 1",
    "gw merge-ready --all",
    "gw q label 1 --queued",
    "gw q repos allow github.com/o/r",
    "gw q merge --json",
    "gw q run --json",
    "gh pr merge 1",
    "gh pr update-branch 1",
    "gh run rerun 1",
    "gw ci-retry 1",
    "glab mr merge 1",
    "gw push",
    "gw push --json",
    "git push",
    "git commit",
    "git merge --ff-only x",
    "git switch x",
    "git symbolic-ref HEAD refs/heads/x",
    "git update-ref refs/heads/x HEAD",
    "git branch -m x",
)


def test_every_skill_is_named_for_its_directory() -> None:
    assert [p.parent.name for p in SKILLS] == [
        "ci-checks",
        "describe-pr",
        "fast-forward",
        "preflight",
        "prune",
        "queued",
        "ship-it",
    ]
    for path in SKILLS:
        front = _frontmatter(path)
        assert re.search(rf"^name: {path.parent.name}$", front, re.M), path
        assert re.search(r"^description: ", front, re.M), path


@pytest.mark.parametrize(
    "path",
    [p for p in SKILLS if p.parent.name != "ship-it"],
    ids=lambda p: p.parent.name,
)
def test_no_skill_preapproves_a_mutation(path: Path) -> None:
    """ship-it's job is publishing; test_ship_it_preapproves_publishing_alone
    holds its list."""
    for tool in _tools(path):
        found = re.fullmatch(r"Bash\((.+?)(:\*)?\)", tool)
        if not found:
            continue
        prefix, wildcard = found.groups()
        for mutation in MUTATIONS:
            # Its own command is the fast-forward skill's job, and
            # test_fast_forward_preapproves_the_conflict_loop_alone holds
            # the rest of its list.
            if path.parent.name == "fast-forward" and "fast-forward" in mutation:
                continue
            covered = mutation.startswith(prefix) if wildcard else mutation == prefix
            assert not covered, (tool, mutation)


def test_only_describe_pr_and_ship_it_edit_a_review() -> None:
    """The user asked for descriptions to be corrected without a prompt, and
    ship-it writes the review it opens."""
    for path in SKILLS:
        edits = [
            t
            for t in _tools(path)
            if t.startswith(("Bash(gh pr edit", "Bash(glab mr update"))
        ]
        assert bool(edits) == (path.parent.name in ("describe-pr", "ship-it")), path


@pytest.mark.parametrize("path", sorted(PLUGIN.glob("skills/**/*.md")), ids=str)
def test_every_link_between_skills_resolves(path: Path) -> None:
    for target in re.findall(r"\]\(([^)#:]+\.md)\)", path.read_text()):
        assert (path.parent / target).is_file(), (path, target)


def test_the_prune_skill_preapproves_reads_and_sync_alone() -> None:
    assert {
        "Bash(gw sync)",
        "Bash(gw list --json)",
        "Bash(gw list --table)",
        "Bash(gw prune --json)",
        "Bash(jq:*)",
    } <= set(_tools(SKILL))


def _filter(command: str) -> str:
    """Read the actual assessment pipeline from the installed skill."""
    found = re.search(
        rf"^{command} --json \| jq -c '(.*?)'\n```",
        SKILL.read_text(),
        re.S | re.M,
    )
    assert found, f"the skill's {command} pipeline is missing"
    return found.group(1)


def _jq(program: str, piped: str) -> dict:
    proc = subprocess.run(
        ["jq", "-c", program], input=piped, capture_output=True, text=True, check=True
    )
    return json.loads(proc.stdout)


def _json(world, entry: str, *args: str, cwd: Path | None = None) -> str:
    proc = subprocess.run(
        argv(entry, *args, "--json"),
        cwd=cwd or world.repo,
        env=env_for(world),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def test_filters_preserve_exact_targets_permissions_and_restore_commands(world) -> None:
    finished = world.worktree("finished'quoted")
    world.commit("finished-file", at=finished)
    world.git("merge", "--quiet", "--squash", "finished'quoted")
    world.git("commit", "--quiet", "-m", "squashed finish")
    exact = world.root / "checkout with spaces and 'quotes'"
    world.git("worktree", "move", str(finished), str(exact))
    empty = world.worktree("empty")
    blocked = world.merged_worktree("stash-blocked")
    (blocked / "README").write_text("stash me")
    world.git("stash", "push", "-m", "user's saved work", at=blocked)
    world.merged_branch("loose'quoted")
    world.git("branch", "loose-empty")
    current = world.merged_worktree("current")
    stale = world.merged_worktree("stale-locked")
    crashed = subprocess.Popen(["true"])
    crashed.wait()
    reason = f"claude agent x (pid {crashed.pid})"
    world.git("worktree", "lock", "--reason", reason, str(stale))
    unfinished = world.worktree("unfinished")
    world.commit("unfinished-file", at=unfinished)
    (unfinished / "README").write_text("stash me too")
    world.git("stash", "push", "-m", "unfinished work", at=unfinished)

    raw = json.loads(_json(world, "gw prune", cwd=current))
    out = _jq(_filter("gw prune"), json.dumps(raw))
    assert out["head"] == raw["head"]
    assert out["lastSync"] == raw["lastSync"]
    assert [row["branch"] for row in out["worktrees"]] == ["finished'quoted"]
    row = out["worktrees"][0]
    assert row == next(v for v in raw["verdicts"] if v["path"] == str(exact))
    assert row["path"] == str(exact)
    assert row["proof"] == "squash"
    assert shlex.split(row["undo"]) == ["git", "branch", "finished'quoted", row["sha"]]
    assert not row["protections"] and not row["stashes"]
    # The main checkout is empty too, but no permission makes it removable.
    assert [v["path"] for v in out["empty"]] == [str(empty)]
    # A kept branch with a stash is kept for its commits, not its stash.
    assert [v["branch"] for v in out["stash_blocked"]] == ["stash-blocked"]
    assert out["stash_blocked"][0]["stashes"]
    assert not any(v["path"] == str(current) for v in out["worktrees"])
    assert [v["path"] for v in out["stale_lock"]] == [str(stale)]

    raw_branches = json.loads(_json(world, "gw branch status"))
    branches = _jq(_filter("gw branch status"), json.dumps(raw_branches))
    assert branches["head"] == raw_branches["head"]
    assert branches["lastSync"] == raw_branches["lastSync"]
    assert [v["branch"] for v in branches["branches"]] == ["loose'quoted"]
    assert branches["branches"][0] == next(
        v for v in raw_branches["verdicts"] if v["branch"] == "loose'quoted"
    )
    undo = branches["branches"][0]
    assert shlex.split(undo["undo"]) == ["git", "branch", "loose'quoted", undo["sha"]]
    assert [v["branch"] for v in branches["empty"]] == ["loose-empty"]
    assert not branches["stash_blocked"]
    assert all(not v["paths"] for v in branches["branches"])


def test_filters_offer_ignored_worktrees_and_keep_stashes_distinct(world) -> None:
    ignored = world.merged_worktree("ignored")
    (ignored / ".gitignore").write_text("secret\n")
    world.git("add", ".gitignore", at=ignored)
    world.git("commit", "--quiet", "-m", "ignore", at=ignored)
    world.git("merge", "--quiet", "--no-ff", "-m", "merged ignore", "ignored")
    (ignored / "secret").write_text("ignored content")
    stashed = world.merged_worktree("loose-stashed")
    (stashed / "README").write_text("saved")
    world.git("stash", "push", "-m", "saved 'subject'", at=stashed)
    world.git("worktree", "remove", str(stashed))
    world.worktree("empty")

    out = _jq(_filter("gw prune"), _json(world, "gw prune"))
    assert [v["branch"] for v in out["worktrees"]] == ["ignored"]
    assert out["worktrees"][0]["ignoredPaths"] == ["secret"]
    assert not out["worktrees"][0]["protections"]
    assert "ignored" not in out
    assert any(v["branch"] == "empty" and not v["eligible"] for v in out["empty"])
    branches = _jq(_filter("gw branch status"), _json(world, "gw branch status"))
    assert not branches["branches"]
    assert [v["branch"] for v in branches["stash_blocked"]] == ["loose-stashed"]
    assert branches["stash_blocked"][0]["stashes"]
    assert branches["stash_blocked"][0]["undo"].startswith("git branch loose-stashed ")


def test_filters_group_a_row_needing_two_values_and_count_a_dirty_one(world) -> None:
    """A hint names every value its row needs, and the filter still reads it
    as grantable; a dirty worktree reads `keep`, so it is counted, not lost."""
    idle = world.worktree("idle")
    (idle / "README").write_text("saved")
    world.git("stash", "push", "-m", "saved", at=idle)
    (world.worktree("busy") / "wip").write_text("x")

    out = _jq(_filter("gw prune"), _json(world, "gw prune"))
    assert [v["branch"] for v in out["empty"]] == ["idle"]
    assert [v["branch"] for v in out["stash_blocked"]] == ["idle"]
    assert out["empty"][0]["protections"] == [
        "its branch has stashes; pass --delete empty --delete stashes",
        "the branch is empty; pass --delete empty --delete stashes",
    ]
    assert out["kept"] == 1

    stashed = world.worktree("loose")
    (stashed / "README").write_text("saved")
    world.git("stash", "push", "-m", "saved", at=stashed)
    world.git("worktree", "remove", str(stashed))
    branches = _jq(_filter("gw branch status"), _json(world, "gw branch status"))
    assert [v["branch"] for v in branches["empty"]] == ["loose"]
    assert [v["branch"] for v in branches["stash_blocked"]] == ["loose"]
    assert branches["empty"][0]["protections"] == [
        "its branch has stashes; pass --delete empty --delete stashes",
        "the branch is empty; pass --delete empty --delete stashes",
    ]


def test_branch_filter_preserves_sync_and_empty_rows(world) -> None:
    world.merged_branch("finished")
    world.git("branch", "empty")
    raw = json.loads(_json(world, "gw branch status"))
    out = _jq(_filter("gw branch status"), json.dumps(raw))
    assert out["head"] == raw["head"]
    assert out["lastSync"] == raw["lastSync"]
    assert [v["branch"] for v in out["empty"]] == ["empty"]
    assert out["branches"] == [v for v in raw["verdicts"] if v["eligible"]]


FAST_FORWARD = PLUGIN / "skills" / "fast-forward" / "SKILL.md"


def _covers(tools: list[str], command: str) -> bool:
    """Would one of these allowed-tools patterns run `command` unasked?"""
    for tool in tools:
        found = re.fullmatch(r"Bash\((.+?)(:\*)?\)", tool)
        if found and (
            command == found.group(1)
            or (found.group(2) and command.startswith(found.group(1)))
        ):
            return True
    return False


def test_fast_forward_preapproves_the_conflict_loop_alone() -> None:
    """The loop the issue asks for runs unasked; anything that drops a
    commit, discards a resolution or leaves the checkout does not."""
    tools = _tools(FAST_FORWARD)
    for wanted in (
        "gw fast-forward --json",
        "gw fast-forward --continue --json",
        "git add README",
    ):
        assert _covers(tools, wanted), wanted
    for refused in (
        "GIT_EDITOR=true git rebase --continue",
        "gw push --json",
        "git rebase --skip",
        "git rebase --abort",
        "git rebase main",
        "git reset --hard",
        "git checkout --theirs README",
        "git stash",
        "git switch main",
        "git push",
        "gw sync",
    ):
        assert not _covers(tools, refused), refused


def test_the_skill_names_the_fields_fast_forward_prints(world) -> None:
    """Every field and result the skill reads is one the CLI prints."""
    from worktrees import fast_forward

    listed = FAST_FORWARD.read_text().split("The result's fields:")[1]
    listed = listed.split("\n\n")[1]
    bullets = [line.removeprefix("- ").split(": ", 1) for line in listed.splitlines()]
    fields = {name for names, _ in bullets for name in re.findall(r"`(\w+)`", names)}
    results = set(re.findall(r"`([a-z-]+)`", bullets[0][1]))

    world.git("switch", "--quiet", "--create", "fix-parser")
    world.commit("README", "branch\n")
    world.git("switch", "--quiet", "main")
    world.commit("README", "main\n")
    world.git("switch", "--quiet", "fix-parser")
    proc = subprocess.run(
        argv("gw fast-forward", "--json"),
        cwd=world.repo,
        env=env_for(world),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1, proc.stderr
    printed = json.loads(proc.stdout)
    assert fields == set(printed) - {"head", "lastSync"}
    assert results == {
        fast_forward.CURRENT,
        fast_forward.FAST_FORWARDED,
        fast_forward.REBASED,
        fast_forward.ROTATED,
        fast_forward.CONFLICT,
        fast_forward.STASH_CONFLICT,
    }


SHIP_IT = PLUGIN / "skills" / "ship-it" / "SKILL.md"
PREFLIGHT = PLUGIN / "skills" / "preflight"
RULES = PREFLIGHT / "rules.json"


def test_ship_it_preapproves_publishing_alone() -> None:
    """Invoking ship-it is the approval for every step of publishing one
    change, and for nothing that removes, bypasses or forces."""
    tools = _tools(SHIP_IT)
    for wanted in (
        "gw branch create fix-parser --json",
        "git switch --create fix-parser",
        "git switch --no-guess fix-parser",
        "gw fast-forward --autostash --json",
        "gw update --json",
        "gw update --continue --json",
        "gw push --ff-only --json",
        "gw push --tag release/v1 --json",
        "gw check ci 41 --wait --json",
        "git add -- README",
        "git commit -m subject",
        "gw fast-forward --continue --json",
        "gw push",
        "gw push --json",
        "gh pr create --base main --head fix-parser --title t --body-file f",
        "gh pr edit 41 --body-file f",
        "gw stack-link 41 42 --json",
        "gw merge 41 --subject s --body-file f --match-head-commit x --json",
        "gh run rerun 7 --failed",
        "gw ci-retry 41 --wait --json",
        "glab mr create --target-branch main --source-branch x --title t --yes",
        "gw q label 41 --queued --shipit --json",
        "glab ci retry 7",
    ):
        assert _covers(tools, wanted), wanted
    for refused in (
        "gw prune --yes",
        "gw remove x --yes",
        "gw branch prune x --yes",
        "gw add x",
        "command gw add x",
        "git push",
        "git push --force origin x",
        "git push origin --delete x",
        "git push --set-upstream origin fix-parser",
        "git push --force-with-lease --force-if-includes origin fix-parser",
        "GIT_EDITOR=true git rebase --continue",
        "git add -A",
        "git add .",
        "git reset --hard",
        "git stash",
        "git rebase --skip",
        "git rebase --abort",
        "git switch main",
        "git branch -D x",
        "git update-ref refs/heads/main x y",
        "gh pr update-branch 1",
        "gh api --method PUT repos/o/r/pulls/41/merge-async",
        "gh pr merge 41 --admin",
        "glab mr merge 41",
        "gw q merge --json",
        "gw q run --json",
        "gw q repos allow github.com/o/r",
        "gh stack link parent child --open",
    ):
        assert not _covers(tools, refused), refused


def test_ship_it_picks_the_base_before_updating_and_links_before_ci() -> None:
    skill = SHIP_IT.read_text()
    update = skill.split("## 3. ", 1)[1].split("## 4. ", 1)[0]
    base = update.index("\ngw stack-link --base --json\n")
    assert base < update.index("\ngw fast-forward --autostash --json\n")
    assert base < update.index("\ngw update --json\n")
    opening = skill.split("## 5. ", 1)[1].split("## 6. ", 1)[0]
    link = "gw stack-link NUMBER --json"
    assert opening.index("gh pr create --base 'BASE'") < opening.index(link)
    numbered = skill.split("## 7. ", 1)[1].split("## 8. ", 1)[0]
    assert numbered.index(link) < numbered.index("gw check ci NUMBER --wait")


def test_ship_it_lands_a_change_without_a_review(world) -> None:
    """The direct route's own commands, in order: a branch cannot exempt
    itself, and the checkout holding the head branch publishes the commit once
    the remote has the exception."""
    body = SHIP_IT.read_text()
    start = body.index("## Straight to the head branch")
    section = body[start : body.index("\n## 1. ", start)]
    main = world.repo
    world.git("init", "--quiet", "--bare", str(world.root / "upstream.git"))
    world.git("remote", "add", "origin", str(world.root / "upstream.git"))
    world.git("push", "--quiet", "origin", "main")
    world.git("fetch", "--quiet", "origin")
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    old = world.git("rev-parse", "origin/main")
    linked = world.worktree("topic")
    exempt = "conventions:\n  except: [merge-by-pull-request]\n"
    new = world.commit(".releasetools.yaml", exempt, at=linked)

    def run(prefix: str) -> subprocess.CompletedProcess[str]:
        command = next(
            line.strip()
            for line in section.splitlines()
            if line.strip().startswith(prefix)
        )
        for name, value in {
            "REMOTE/HEAD_BRANCH": "origin/main",
            "'PATH'": shlex.quote(str(main)),
            "'NEW'": new,
            "gw push": shlex.join(argv("gw push")),
        }.items():
            command = command.replace(name, value)
        return subprocess.run(
            ["sh", "-c", command],
            cwd=linked,
            env=online(world),
            capture_output=True,
            text=True,
        )

    assert run("git show").returncode == 128
    assert world.git("rev-parse", "HEAD", at=main) == old
    merged = run("cd 'PATH' && git merge")
    assert merged.returncode == 0, merged.stderr
    assert run("cd 'PATH' && gw push").returncode == 3
    world.git("push", "--quiet", "origin", "main")
    assert run("git show").stdout == exempt
    new = world.commit("next.txt", at=linked)
    merged = run("cd 'PATH' && git merge")
    assert merged.returncode == 0, merged.stderr
    pushed = run("cd 'PATH' && gw push")
    assert pushed.returncode == 0, pushed.stderr
    assert json.loads(pushed.stdout)["pushed"] == new


def test_ship_it_never_writes_a_flag_that_bypasses_or_forces() -> None:
    """Its allow patterns match prefixes, so a trailing --force or --admin
    would run unasked; the skill's own commands never carry one."""
    commands = re.findall(r"^(?:gh|glab|git|gw push) .+$", SHIP_IT.read_text(), re.M)
    assert commands
    flags = ("--force", "-f", "--admin", "--auto", "--delete-branch", "-A")
    for command in commands:
        words = shlex.split(command.replace('"$(cat FILE)"', "FILE"))
        for flag in flags:
            assert flag not in words, command


def test_ship_it_replaces_a_remote_copy_only_after_the_check() -> None:
    text = SHIP_IT.read_text()
    replacing = re.findall(r"^gw push .*--replace.*$", text, re.M)
    assert replacing == ["gw push --replace --json"]
    section = text.split("### Replacing the remote copy", 1)[1].split("\n## ", 1)[0]
    assert section.index("git range-diff") < section.index(replacing[0])


def test_ship_it_deletes_only_named_branches_proved_merged() -> None:
    """`--delete` would lift a protection, and `--all` or `gw prune` would
    reach branches and worktrees this run did not merge."""
    text = SHIP_IT.read_text()
    removals = re.findall(
        r"^(?:command )?(?:gw (?:branch prune|prune|remove)|git branch -[dD]) ?.*$",
        text,
        re.M,
    )
    assert removals == ["gw branch prune 'BRANCH_1' 'BRANCH_2' --yes --json"]


@pytest.mark.parametrize(
    "command",
    [
        "git fetch origin SHA",
        "git fetch origin +SHA:refs/heads/main",
        "git fetch --force origin SHA:refs/heads/main",
        "git fetch -f origin SHA:refs/heads/main",
        "git merge-base HEAD origin/main",
    ],
)
def test_ship_it_does_not_preapprove_fetch_or_merge_base(command: str) -> None:
    assert not _covers(_tools(SHIP_IT), command)
    allowed = json.loads(RULES.read_text())["permissions"]["allow"]
    assert not _covers([rule.replace(" *)", ":*)") for rule in allowed], command)
    words = shlex.split(command)
    for rule in _codex_rules():
        if rule["decision"] == "allow":
            assert not all(
                word in part if isinstance(part, list) else word == part
                for word, part in zip(words, rule["pattern"], strict=False)
            ), rule


@pytest.mark.parametrize(
    "ref", ["refs/pull/NUMBER/head", "refs/merge-requests/NUMBER/head"]
)
def test_ship_it_fetches_a_fork_review_at_its_checked_head(world, ref) -> None:
    clone = world.root / "shipping"
    world.git("clone", "--no-local", "--quiet", str(world.repo), str(clone))
    original = world.git("rev-parse", "HEAD", at=clone)
    world.git("switch", "--detach", original)
    reviewed = world.commit(".releasetools.yaml", "release:\n  release_tag_by: user\n")
    world.git("update-ref", ref.replace("NUMBER", "41"), reviewed)
    world.git("switch", "main")
    with pytest.raises(subprocess.CalledProcessError):
        world.git("cat-file", "-e", reviewed, at=clone)

    body = SHIP_IT.read_text()
    fetch = next(
        line
        for line in body.splitlines()
        if line.startswith("git fetch ") and ref in line
    )
    fetch = fetch.replace("'REMOTE'", "'origin'").replace("NUMBER", "41")
    for expected, status in [(original, 1), (reviewed, 0)]:
        proc = subprocess.run(
            ["sh", "-c", fetch.replace("HEAD_SHA", expected)],
            cwd=clone,
            env=env_for(world),
            capture_output=True,
            text=True,
        )
        assert proc.returncode == status, proc.stderr
    config = world.git("show", reviewed + ":.releasetools.yaml", at=clone)
    assert config.endswith("release_tag_by: user")
    assert world.git("rev-parse", "HEAD", at=clone) == original
    assert world.git("rev-parse", "origin/main", at=clone) == original


def test_ship_it_takes_trailers_from_ci_without_fetching() -> None:
    body = SHIP_IT.read_text().split("---", 2)[-1]
    start = body.index("For GitHub, `gw merge` builds the squash message")
    trailers = body[start : body.index("Merge one review:", start)]
    assert "pr.trailers" in trailers
    assert not re.search(r"\bgit (fetch|merge-base)\b|\bawk\b|BASE_SHA", trailers)


def test_rules_cover_ship_it_and_authorized_direct_pushes() -> None:
    """Shared permissions cover ship-it and direct repository publication."""
    wanted = json.loads(RULES.read_text())["permissions"]
    allow = re.findall(r"^Bash\((.+?)(?: \*)?\)$", "\n".join(wanted["allow"]), re.M)
    assert len(allow) == len(wanted["allow"])
    tools = {
        found.group(1)
        for tool in _tools(SHIP_IT)
        if (found := re.fullmatch(r"Bash\((.+?)(?::\*)?\)", tool))
    }
    assert set(allow) <= tools | {"git push", "gw q scope", "gw q merge", "gw q run"}
    for publishing in (
        "git commit",
        "gw push",
        "gh pr create",
        "gh pr edit",
        "gw merge",
        "gh run rerun",
        "gw ci-retry",
        "glab mr create",
        "glab mr update",
        "gw q label",
        "gw q merge",
        "gw q run",
        "glab ci retry",
        "gw fast-forward",
        "gw branch create",
    ):
        assert publishing in allow, publishing


# Commands that skip the checks in gw push, gw fast-forward and gw merge, in
# Claude Code's pattern syntax. The bundles allow only; skills must not run
# these.
RAW = [
    "git push --force *",
    "git push * --force",
    "git push --force-with-lease*",
    "git push * --force-with-lease*",
    "git rebase *",
    "gh pr merge *",
    "glab mr merge *",
    "gh stack merge *",
    "gh api *merge*",
]


def _raw(command: str) -> bool:
    """Does `command` match a RAW pattern? `*` matches any text, as Claude
    Code's does, and the match skips a leading assignment, as a deny rule's
    does."""
    words = command.split()
    while words and re.fullmatch(r"[A-Z_]+=\S*", words[0]):
        words.pop(0)
    bare = " ".join(words)
    return any(
        re.fullmatch(".*".join(map(re.escape, rule.split("*"))), bare) for rule in RAW
    )


def test_the_bundles_hold_allow_rules_only() -> None:
    assert list(json.loads(RULES.read_text())["permissions"]) == ["allow"]
    assert {rule["decision"] for rule in _codex_rules()} == {"allow"}


@pytest.mark.parametrize(
    "command",
    [
        "git push --force-with-lease --force-if-includes origin fix-parser",
        "git push --force-with-lease=refs/heads/x:abc origin x",
        "git push origin x --force-with-lease",
        "git push --force origin x",
        "git rebase main",
        "GIT_EDITOR=true git rebase --continue",
        "gh pr merge 41 --squash",
        "gh stack merge 41",
        "gh api --method PUT repos/o/r/pulls/41/merge",
    ],
)
def test_raw_matches_raw_pushes_rebases_and_merges(command: str) -> None:
    """gw push, gw fast-forward and gw merge check what these skip."""
    assert _raw(command), command


@pytest.mark.parametrize(
    "command",
    [
        "gw push --json",
        "gw fast-forward --continue --json",
        "gw merge 41 --match-head-commit x --json",
        "git push origin v1.0.0",
    ],
)
def test_raw_leaves_the_checked_commands_alone(command: str) -> None:
    assert not _raw(command), command


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_no_skill_runs_a_raw_publishing_command(path: Path) -> None:
    lines = re.findall(r"^\S.*$", path.read_text().split("---", 2)[-1], re.M)
    for line in lines:
        assert not _raw(line.strip()), line


def _codex_source() -> str:
    return (PREFLIGHT / "worktrees.rules").read_text()


def _codex_rules() -> list[dict]:
    rules: list[dict] = []
    exec(_codex_source(), {"prefix_rule": lambda **rule: rules.append(rule)})
    return rules


def _codex_decision(command: str) -> str | None:
    words = shlex.split(command)
    decisions = {
        rule["decision"]
        for rule in _codex_rules()
        if len(words) >= len(rule["pattern"])
        and all(
            word in part if isinstance(part, list) else word == part
            for word, part in zip(words, rule["pattern"], strict=False)
        )
    }
    return next((d for d in ("forbidden", "prompt", "allow") if d in decisions), None)


CODEX_PUSHES = [
    "git push",
    "git push origin main",
    "git push --set-upstream origin fix-parser",
    "git push origin v1.0.0",
    "git push --force-with-lease --force-if-includes origin fix-parser",
    "git push --force-with-lease=refs/heads/x:abc origin x",
    "git push origin x --force-with-lease",
]


@pytest.mark.parametrize("command", CODEX_PUSHES)
def test_codex_rules_allow_authorized_pushes(command: str) -> None:
    assert _codex_decision(command) == "allow", command


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("codex") is None, reason="codex is not installed")
@pytest.mark.parametrize(
    ("command", "decision"),
    [
        *((command, "allow") for command in CODEX_PUSHES),
        ("gw push --json", "allow"),
        ("gw push --tag release/v1 --json", "allow"),
        ("gw fast-forward --continue --json", "allow"),
        ("gw merge 41 --match-head-commit abc --json", "allow"),
        ("gw q merge --json", "allow"),
        ("gw q run --every 5m --json", "allow"),
        ("gw q label 41 --queued", "allow"),
        ("gw q repos allow github.com/o/r", None),
        ("glab mr merge 41", None),
        (
            "node /installed/agent-tags.mjs publish --commit "
            + "a" * 40
            + " --repository https://github.com/o/r",
            "allow",
        ),
        ("node /repo/agent-tags.mjs publish --commit " + "a" * 40, None),
        ("node /installed/agent-tags.mjs publish --tag v1.0.0", None),
    ],
)
def test_codex_evaluates_publishing_rules(
    tmp_path: Path, command: str, decision: str | None
) -> None:
    rules = tmp_path / "worktrees.rules"
    rules.write_text(_codex_source())
    other = tmp_path / "other.rules"
    other.write_text(
        'prefix_rule(pattern=[["git", "gh"]], decision="allow")\n'
        'prefix_rule(pattern=["node", "/installed/agent-tags.mjs", '
        '"publish", "--commit"], decision="allow")\n'
    )
    p = subprocess.run(
        [
            "codex",
            "execpolicy",
            "check",
            "--rules",
            str(rules),
            "--rules",
            str(other),
            "--",
            *shlex.split(command),
        ],
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout).get("decision") == decision, p.stdout


@pytest.mark.parametrize(
    "command",
    [
        "gw sync",
        "gw fast-forward --autostash --json",
        "gw update --json",
        "gw update --continue --json",
        "gw push --ff-only --json",
        "gw push --tag release/v1 --json",
        "gw branch create fix-parser --json",
        "git switch --create fix-parser",
        "git switch --no-guess fix-parser",
        "git commit -m subject",
        "gw push --json",
        "gw fast-forward --continue --json",
        "gw merge 41 --subject s --body-file f --match-head-commit x --json",
    ],
)
def test_codex_rules_cover_what_ship_it_writes_or_fetches(command: str) -> None:
    """Codex has no per-skill pre-approval, and its sandbox keeps `.git`
    read-only and offline, so each command that writes a ref or reaches the
    remote needs a rule."""
    assert _codex_decision(command) == "allow", command


@pytest.mark.parametrize(
    "command",
    [
        "git switch main",
        "git switch -",
        "gw prune --yes",
        "git rebase --continue",
    ],
)
def test_codex_rules_refuse_what_ship_it_never_runs(command: str) -> None:
    assert _codex_decision(command) != "allow", command


def test_codex_merge_rule_allows_only_the_merge_command() -> None:
    rules = _codex_rules()
    merge = [rule for rule in rules if rule["pattern"] == ["gw", "merge"]]
    assert len(merge) == 1
    assert merge[0]["decision"] == "allow"
    for rule in rules:
        if rule["decision"] == "allow":
            assert rule["pattern"][:2] != ["gh", "api"]


def test_preflight_runs_only_when_called_by_name() -> None:
    """It changes what runs without asking, so neither client starts it from
    its description."""
    front = _frontmatter(PREFLIGHT / "SKILL.md")
    assert re.search(r"^disable-model-invocation: true$", front, re.M)
    policy = (PREFLIGHT / "agents" / "openai.yaml").read_text()
    assert policy == "policy:\n  allow_implicit_invocation: false\n"


def test_preflight_preapproves_no_write() -> None:
    """The copy over a settings file reaches the client's own prompt."""
    for tool in _tools(PREFLIGHT / "SKILL.md"):
        assert tool not in ("Write", "Edit"), tool
        assert not re.match(r"Bash\((cp|mv|tee|mkdir|rm|git commit)\b", tool), tool


def _preflight(command: str) -> str:
    """The jq program the preflight skill runs in `command`'s shape."""
    found = re.findall(
        rf"^jq --slurpfile want RULES '(.+)' TARGET{re.escape(command)}$",
        (PREFLIGHT / "SKILL.md").read_text(),
        re.M,
    )
    assert len(found) == 1, command
    return found[0]


def _preflight_jq(program: str, settings: dict | None, tmp_path: Path) -> Any:
    if settings is None:
        flags, files = ["-n"], []
        program = "{} | " + program
    else:
        target = tmp_path / "settings.json"
        target.write_text(json.dumps(settings))
        flags, files = [], [str(target)]
    proc = subprocess.run(
        ["jq", *flags, "--slurpfile", "want", str(RULES), program, *files],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


def test_preflight_appends_each_missing_rule_once_and_keeps_the_rest(
    tmp_path: Path,
) -> None:
    wanted = json.loads(RULES.read_text())["permissions"]
    held = wanted["allow"][4]
    settings = {
        "env": {"TOKEN": "x"},
        "permissions": {"allow": ["Bash(mutex list:*)", held], "ask": ["Bash(rm *)"]},
        "autoMode": {"environment": ["trusted"]},
    }
    missing, merge = _preflight(""), _preflight(" > TEMP")

    assert _preflight_jq(missing, settings, tmp_path) == [
        rule for rule in wanted["allow"] if rule != held
    ]
    merged = _preflight_jq(merge, settings, tmp_path)
    assert list(merged) == ["env", "permissions", "autoMode"]
    assert merged["env"] == settings["env"]
    assert merged["autoMode"] == settings["autoMode"]
    assert merged["permissions"] == {
        "allow": [
            "Bash(mutex list:*)",
            held,
            *(rule for rule in wanted["allow"] if rule != held),
        ],
        "ask": ["Bash(rm *)"],
    }
    assert _preflight_jq(merge, merged, tmp_path) == merged
    assert _preflight_jq(missing, merged, tmp_path) == []


def test_preflight_writes_every_rule_into_a_missing_file(tmp_path: Path) -> None:
    wanted = json.loads(RULES.read_text())
    assert _preflight_jq(_preflight(" > TEMP"), None, tmp_path) == wanted


def _merge_codex(target: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(PREFLIGHT / "merge_codex_rules.py"), str(target)],
        capture_output=True,
        text=True,
    )


def test_codex_preflight_prepares_a_missing_file_without_writing_it(tmp_path) -> None:
    target = tmp_path / "codex home" / "rules" / "worktrees.rules"
    proc = _merge_codex(target)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == (PREFLIGHT / "worktrees.rules").read_text()
    assert not target.parent.exists()


def test_codex_preflight_keeps_existing_rules_and_appends_missing_ones_once(
    tmp_path,
) -> None:
    target = tmp_path / "worktrees.rules"
    held = (
        "# Keep my policy.\n"
        'prefix_rule(pattern=["make", "ci"], decision="allow")\n'
        'prefix_rule(pattern=["gw", "push"], decision="prompt")\n'
        "prefix_rule(decision='allow', pattern=['gw', 'merge'])"
    )
    target.write_text(held)
    target.chmod(0o600)
    proc = _merge_codex(target)
    assert proc.returncode == 0, proc.stderr
    assert target.read_text() == held
    assert target.stat().st_mode & 0o777 == 0o600
    assert proc.stdout.startswith(held + "\n")
    rules: list[dict] = []
    exec(proc.stdout, {"prefix_rule": lambda **rule: rules.append(rule)})
    assert rules[:3] == [
        {"pattern": ["make", "ci"], "decision": "allow"},
        {"pattern": ["gw", "push"], "decision": "prompt"},
        {"pattern": ["gw", "merge"], "decision": "allow"},
    ]
    assert sum(rule["pattern"] == ["gw", "merge"] for rule in rules) == 1
    assert all(rule["decision"] == "allow" for rule in rules[3:])
    target.write_text(proc.stdout)
    repeated = _merge_codex(target)
    assert repeated.returncode == 0, repeated.stderr
    assert repeated.stdout == proc.stdout


# The forbidden rules worktrees.rules shipped through 0.17.0, as written.
SHIPPED_DENIALS = """\
prefix_rule(
    pattern=["git", "push", ["--force", "-f"]],
    decision="forbidden",
    justification="Use a normal push or an explicitly authorized lease.",
)
prefix_rule(
    pattern=["git", "rebase"],
    decision="forbidden",
    justification="Use gw fast-forward, and gw fast-forward --continue.",
)
prefix_rule(
    pattern=["gh", ["pr", "stack"], "merge"],
    decision="forbidden",
    justification="Use gw merge.",
)
prefix_rule(
    pattern=["gh", "api"],
    decision="forbidden",
    justification="Use gw merge or gw stack-link for writes, and gh pr view or gw ci-checks for reads.",
)
"""  # noqa: E501


def test_codex_preflight_retires_only_the_denials_it_shipped(tmp_path) -> None:
    target = tmp_path / "worktrees.rules"
    custom = (
        'prefix_rule(pattern=["git", "push"], decision="forbidden", '
        'justification="Company policy")\n'
        'prefix_rule(pattern=["git", "rebase"], decision="forbidden")\n'
    )
    retired = (
        'prefix_rule(pattern=["git", "push"], decision="forbidden", '
        'justification="Use gw push.")\n'
    )
    custom = "# Café: " + retired + custom
    held = (
        custom
        + retired
        + (
            'prefix_rule(pattern=["git", "push", ["--force", "--force-with-lease"]], '
            'decision="forbidden", justification="Use gw push.")\n'
        )
        + SHIPPED_DENIALS
    )
    target.write_text(held)
    result = _merge_codex(target)
    assert result.returncode == 0, result.stderr
    assert target.read_text() == held
    assert result.stdout.startswith(custom)
    rules = []
    exec(result.stdout, {"prefix_rule": lambda **rule: rules.append(rule)})
    assert [rule for rule in rules if rule["decision"] == "forbidden"] == [
        {
            "pattern": ["git", "push"],
            "decision": "forbidden",
            "justification": "Company policy",
        },
        {"pattern": ["git", "rebase"], "decision": "forbidden"},
    ]
    assert any(
        rule["pattern"] == ["git", "push"] and rule["decision"] == "allow"
        for rule in rules
    )
    target.write_text(result.stdout)
    assert _merge_codex(target).stdout == result.stdout


@pytest.mark.parametrize("contents", [b"prefix_rule(\n", b"\xff"])
def test_codex_preflight_refuses_a_broken_file_without_output(
    tmp_path, contents
) -> None:
    target = tmp_path / "worktrees.rules"
    target.write_bytes(contents)
    proc = _merge_codex(target)
    assert proc.returncode == 1
    assert str(target) in proc.stderr
    assert not proc.stdout
    assert target.read_bytes() == contents


def test_codex_preflight_reads_rules_without_executing_them(tmp_path) -> None:
    target = tmp_path / "worktrees.rules"
    marker = tmp_path / "executed"
    held = f"open({str(marker)!r}, 'w').write('executed')\n"
    target.write_text(held)
    proc = _merge_codex(target)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith(held)
    assert not marker.exists()


def test_preflight_reads_its_checks_alone() -> None:
    tools = _tools(PREFLIGHT / "SKILL.md")
    assert _covers(tools, "gw check config --json")
    for refused in ("gw check config --json; gw sync", "gh api -X PATCH repos/o/r"):
        assert not _covers(tools, refused), refused


def _skill_filter(skill: str, command: str, nth: int = 0) -> tuple[list[str], str]:
    """The flags and program the skill's `nth` pipe of `command`'s JSON uses."""
    found = re.findall(
        rf"^{re.escape(command)} \| jq ((?:-[cr] ?|--arg \w+ '\w+' ?)+)'(.*?)'$",
        (PLUGIN / "skills" / skill / "SKILL.md").read_text(),
        re.S | re.M,
    )
    assert len(found) > nth, f"the {skill} skill's {command} pipeline is missing"
    flags, program = found[nth]
    return shlex.split(flags), program


def _run_jq(flags: list[str], program: str, piped: str, **args: str) -> str:
    for name, value in args.items():
        at = flags.index(name)
        flags = [*flags[: at + 1], value, *flags[at + 2 :]]
    proc = subprocess.run(
        ["jq", *flags, program], input=piped, capture_output=True, text=True, check=True
    )
    return proc.stdout


@pytest.mark.parametrize(
    ("command", "receipt", "expected"),
    [
        ("github", {"state": "OPEN", "mergeCommit": {"oid": "a" * 40}}, ""),
        ("github", {"state": "MERGED", "mergeCommit": {"oid": "b" * 40}}, "b" * 40),
        ("github", {"state": "MERGED", "mergeCommit": None}, ""),
        ("gitlab", {"state": "opened", "merge_commit_sha": "c" * 40}, ""),
        ("gitlab", {"state": "merged", "sha": "a" * 40}, ""),
        ("gitlab", {"state": "merged", "squash_commit_sha": "bad"}, ""),
        ("gitlab", {"state": "merged", "squash_commit_sha": "d" * 40}, "d" * 40),
        (
            "gitlab",
            {
                "state": "merged",
                "merge_commit_sha": "e" * 40,
                "squash_commit_sha": "f" * 40,
            },
            "e" * 40,
        ),
    ],
)
def test_ship_it_reads_the_landed_commit(command, receipt, expected) -> None:
    read = {
        "github": "gh pr view NUMBER --repo 'REPOSITORY' --json state,mergeCommit",
        "gitlab": "glab mr view NUMBER --repo 'REPOSITORY' --output json",
    }[command]
    flags, program = _skill_filter("ship-it", read)
    assert _run_jq(flags, program, json.dumps(receipt)).strip() == expected


@pytest.mark.parametrize("status", ["failed", "pending", "enqueued"])
def test_ship_it_keeps_earlier_receipts_in_a_partial_batch(status) -> None:
    merged = [{"number": 41, "sha": "a" * 40}, {"number": 42, "sha": None}]
    result = {
        "merged": merged,
        "status": status,
        "sha": "b" * 40,
        "remaining": [{"number": 43, "headSha": "c" * 40}],
    }
    flags, program = _skill_filter("ship-it", "cat RESULT")
    assert json.loads(_run_jq(flags, program, json.dumps(result))) == merged
    result["merged"] = []
    assert json.loads(_run_jq(flags, program, json.dumps(result))) == []


def test_worktrees_grants_no_release_publisher() -> None:
    allow = json.loads(RULES.read_text())["permissions"]["allow"]
    for command in (
        "release-tag publish --commit " + "a" * 40,
        "release-tag v1.0.0 --commit " + "a" * 40,
        "node /installed/release/bin/agent-tags.mjs publish --commit " + "a" * 40,
        "node /project/agent-tags.mjs publish --commit " + "a" * 40,
        "gh workflow run publish.yml",
        "git tag --sign v1.0.0",
    ):
        assert not _covers(_tools(SHIP_IT), command)
        assert not _covers([rule.replace(" *)", ":*)") for rule in allow], command)
        assert _codex_decision(command) != "allow"
    assert not _covers(_tools(SHIP_IT), "git push origin refs/tags/v1.0.0")


def test_ship_it_finds_the_checkout_holding_the_head_branch(world) -> None:
    from test_sync import origin

    world.worktree("feature")
    raw = json.loads(_json(world, "gw list"))
    flags, program = _skill_filter("ship-it", "gw list --json", nth=1)
    out = json.loads(_run_jq(flags, program, json.dumps(raw)))
    main = next(row for row in raw["worktrees"] if row["main"])
    assert out == {"branch": "main", "path": main["path"]}

    origin(world)
    world.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    world.git("switch", "-q", "--detach", at=Path(main["path"]))
    raw = json.loads(_json(world, "gw list"))
    assert raw["head"]["ref"] == "refs/remotes/origin/main"
    out = json.loads(_run_jq(flags, program, json.dumps(raw)))
    assert out == {"branch": "main", "path": None}


def test_ci_projection_keeps_the_failures_and_the_head(world, network) -> None:
    from test_ci import _check, _pr
    from test_sync import origin

    origin(world)
    world.git("switch", "-qc", "feature")
    network.answer(
        {
            "$view": _pr(
                number=42,
                statusCheckRollup=[
                    _check("tests"),
                    _check("lint", conclusion="FAILURE"),
                ],
            )
        }
    )
    proc = subprocess.run(
        argv("gw check ci", "42", "--json"),
        cwd=world.repo,
        env=network.env(),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    flags, program = _skill_filter("ci-checks", "gw check ci 42 --json")
    out = json.loads(_run_jq(flags, program, proc.stdout))
    raw = json.loads(proc.stdout)
    assert out["pr"] == {
        "number": raw["pr"]["number"],
        "headSha": raw["pr"]["headSha"],
        "mergeStateStatus": raw["pr"]["mergeStateStatus"],
    }
    assert out["checksState"] == "failed"
    assert out["stale"] is False
    assert out["failing"] == [
        {"name": "lint", "workflow": "CI", "link": raw["checks"][1]["link"]}
    ]


@pytest.mark.parametrize("name", ["hooks.json", "codex.json"])
def test_each_client_hands_the_session_its_rules(name: str) -> None:
    """The hook's own command prints session.md as the context JSON."""
    hooks = json.loads((PLUGIN / "hooks" / name).read_text())["hooks"]
    assert list(hooks) == ["SessionStart"]
    command = hooks["SessionStart"][0]["hooks"][0]["command"]
    proc = subprocess.run(
        ["sh", "-c", command],
        env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN)},
        capture_output=True,
        text=True,
        check=True,
    )
    out = json.loads(proc.stdout)["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    assert out["additionalContext"] == (PLUGIN / "session.md").read_text()


def test_codex_names_its_hooks() -> None:
    manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text())
    assert manifest["hooks"] == "./hooks/codex.json"
