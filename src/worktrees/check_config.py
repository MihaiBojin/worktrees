"""Whether gw and its agent plugin are set up for this user and repository.

Every check reads; none writes. Each answers with a status and, when the
status is not `ok`, the fix for a person or the preflight skill to apply.
"""

from __future__ import annotations

import json
import os
import shlex
from collections.abc import Callable
from pathlib import Path

from . import branch_forge, forge, sync
from . import repo as R

OK, MISSING, WRONG, SKIPPED = "ok", "missing", "wrong", "skipped"

MARKETPLACE = "MihaiBojin/agent-plugins"
PLUGIN = "worktrees@mihaibojin"
# What `gw merge` needs GitHub to write when it squashes a stack's lower pull
# requests in one call: each one's reviewed title and body.
SQUASH = {
    "squash_merge_commit_title": "PR_TITLE",
    "squash_merge_commit_message": "PR_BODY",
}


def _check(name: str, status: str, detail: str, fix: str = "") -> dict:
    return {"name": name, "status": status, "detail": detail, "fix": fix or None}


def run(plugin: tuple[str, bool]) -> list[dict]:
    """Every check, in the order a person fixes them."""
    forge_cli, target = _forge_cli()
    return [
        forge_cli,
        _squash(target, forge_cli["status"]),
        _claude(_home("CLAUDE_CONFIG_DIR", ".claude") / "settings.json"),
        _codex(_home("CODEX_HOME", ".codex") / "config.toml"),
        _shell(plugin),
    ]


def _forge_cli() -> tuple[dict, tuple[str, str, str] | None]:
    """Whether the forge's CLI is installed and signed in for the default
    remote's host, and the tool, host and `owner/repo` it reads."""
    name = "forge-cli"
    remote = R.remote()
    if not remote:
        return _check(name, SKIPPED, "no default remote"), None
    selected = branch_forge.provider(remote)
    if selected is None:
        return _check(name, SKIPPED, f"{remote} is not on GitHub or GitLab"), None
    tool, repository = selected
    host, path = repository.split("/", 1)
    target = (tool, host, path)
    if not branch_forge.available(tool):
        site = (
            "https://cli.github.com"
            if tool == "gh"
            else "https://gitlab.com/gitlab-org/cli"
        )
        return _check(
            name, MISSING, f"{tool} is not installed", f"install {tool}: {site}"
        ), target
    if sync.offline():
        detail = (
            f"{tool} is installed; {sync.OFFLINE} is set, so its sign-in is not checked"
        )
        return _check(name, SKIPPED, detail), target
    if not forge.authenticated(tool, host):
        fix = shlex.join([tool, "auth", "login", "--hostname", host])
        detail = (
            f"{tool} auth status --hostname {host} failed: not signed in, "
            "or the host is unreachable"
        )
        return _check(name, MISSING, detail, fix), target
    return _check(name, OK, f"{tool} is signed in to {host}"), target


def _squash(target: tuple[str, str, str] | None, signed_in: str) -> dict:
    """Whether GitHub writes a squash commit from the pull request's title
    and body."""
    name = "squash-defaults"
    if target is None:
        return _check(name, SKIPPED, "no GitHub remote")
    tool, host, path = target
    if tool != "gh":
        return _check(name, SKIPPED, "GitLab takes the squash message gw merge passes")
    if sync.offline():
        return _check(name, SKIPPED, f"{sync.OFFLINE} is set")
    if signed_in != OK:
        return _check(name, SKIPPED, "gh is not signed in")
    hostname = [] if host == "github.com" else ["--hostname", host]
    read = ["gh", "api", f"repos/{path}", *hostname]
    settings = forge.document(read)
    if settings is None:
        return _check(name, SKIPPED, f"{shlex.join(read)} failed")
    if any(key not in settings for key in ("allow_squash_merge", *SQUASH)):
        return _check(
            name, SKIPPED, f"GitHub shows {path}'s merge settings only to its admins"
        )
    wanted = {"allow_squash_merge": True, **SQUASH}
    wrong = [key for key, value in wanted.items() if settings[key] != value]
    if not wrong:
        return _check(
            name, OK, f"{path} squashes with each pull request's title and body"
        )
    fix = ["gh", "api", "-X", "PATCH", f"repos/{path}", *hostname]
    if "allow_squash_merge" in wrong:
        fix += ["-F", "allow_squash_merge=true"]
    for key, value in SQUASH.items():
        fix += ["-f", f"{key}={value}"]
    found = ", ".join(f"{key} is {json.dumps(settings[key])}" for key in wrong)
    return _check(
        name,
        WRONG,
        f"{path}: {found}; gw merge squashes a stack's lower pull requests "
        "with these settings",
        shlex.join(fix),
    )


def _home(variable: str, name: str) -> Path:
    """A client's own directory for this user. A project's is never read: an
    install there keeps its own version and conflicts with the user's."""
    return Path(os.environ.get(variable) or Path.home() / name)


def _claude(path: Path) -> dict:
    """Whether the user's Claude Code settings enable the plugin."""
    return _enabled(
        "claude-code",
        path,
        json.loads,
        lambda settings: _table(settings, "enabledPlugins").get(PLUGIN),
        f"claude plugin marketplace add {MARKETPLACE}\nclaude plugin install {PLUGIN}",
        f"claude plugin enable {PLUGIN}",
    )


def _codex(path: Path) -> dict:
    """Whether the user's Codex config enables the plugin."""
    import tomllib

    return _enabled(
        "codex",
        path,
        tomllib.loads,
        lambda config: _table(_table(config, "plugins"), PLUGIN).get("enabled"),
        f"codex plugin marketplace add {MARKETPLACE}\ncodex plugin add {PLUGIN}",
        f'set enabled = true under [plugins."{PLUGIN}"] in {path}',
    )


def _enabled(
    name: str,
    path: Path,
    parse: Callable[[str], object],
    state: Callable[[dict], object],
    install: str,
    enable: str,
) -> dict:
    if not path.parent.is_dir():
        return _check(name, SKIPPED, f"{path.parent} does not exist")
    try:
        config = parse(path.read_text())
    except FileNotFoundError:
        config = {}
    except (OSError, ValueError) as exc:
        return _check(name, WRONG, f"{path} does not parse: {exc}", f"correct {path}")
    if not isinstance(config, dict):
        return _check(name, WRONG, f"{path} is not an object", f"correct {path}")
    found = state(config)
    if found is None:
        return _check(name, MISSING, f"{path} does not enable {PLUGIN}", install)
    if found is not True:
        return _check(name, WRONG, f"{path} disables {PLUGIN}", enable)
    return _check(name, OK, f"{path} enables {PLUGIN}")


def _table(settings: dict, key: str) -> dict:
    value = settings.get(key)
    return value if isinstance(value, dict) else {}


def _shell(plugin: tuple[str, bool]) -> dict:
    """Whether the shell plugin here is the release these commands are."""
    text, same = plugin
    name = "shell-plugin"
    detail = " ".join(text.splitlines())
    if same:
        return _check(name, OK, detail)
    from .cli import PLUGIN_VERSION

    install = "https://github.com/MihaiBojin/worktrees#install"
    if not os.environ.get(PLUGIN_VERSION):
        return _check(name, MISSING, detail, install)
    first, _, rest = text.partition("\n")
    return _check(name, WRONG, first, rest or install)


def passed(checks: list[dict]) -> bool:
    return all(c["status"] in (OK, SKIPPED) for c in checks)
