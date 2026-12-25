# Configuration checks

`gw check config` checks whether gw is set up in the repository it runs in, and
whether your Claude Code and Codex enable the agent plugin. It reads; it
writes no file, no ref and no forge setting, and it never syncs first. Run it
in each repository, and again when its GitHub settings or your plugins change.

```console
gw check config          # one line a check, with its fix
gw check config --json   # every check as data
```

Each check has a status: `ok`, `missing`, `wrong` or `skipped`. A check that
is `missing` or `wrong` carries its fix: a command to paste, or a file and
the lines it needs. Exit 0 means every check that ran is `ok`; exit 1 means
at least one is `missing` or `wrong`. Outside a repository it exits 3.

| check | ok when | skipped when |
| --- | --- | --- |
| `forge-cli` | `gh auth status --hostname HOST` succeeds for a GitHub remote, `glab auth status` for a GitLab one | no default remote, a remote on another host, or `WORKTREES_OFFLINE` once the CLI is found installed |
| `squash-defaults` | GitHub's `allow_squash_merge` is true, `squash_merge_commit_title` is `PR_TITLE` and `squash_merge_commit_message` is `PR_BODY` | no GitHub remote, `gh` not signed in, `WORKTREES_OFFLINE`, or a repository whose settings GitHub does not show to this account |
| `claude-code` | `~/.claude/settings.json` enables `worktrees@mihaibojin` | `~/.claude` does not exist |
| `codex` | `~/.codex/config.toml` enables `worktrees@mihaibojin` | `~/.codex` does not exist |
| `shell-plugin` | `WORKTREES_PLUGIN_VERSION` is the release of these commands | never |

## Squash defaults

`gw merge` merges a native stack's lower pull requests in one call, and
GitHub writes each one's squash commit from the repository's settings. With
the title set to `PR_TITLE` and the message to `PR_BODY`, each pull
request's reviewed title and body become its commit. The fix is a command
for the repository's admin to run:

```console
gh api -X PATCH repos/OWNER/REPO -f squash_merge_commit_title=PR_TITLE -f squash_merge_commit_message=PR_BODY
```

It adds `-F allow_squash_merge=true` when squash merging is off, and
`--hostname HOST` for a GitHub Enterprise host. gw reads these settings with
`gh api repos/OWNER/REPO` and never writes them.

## The agent plugin

Install it at user level. A project install keeps its own version and
conflicts with the user's, so the checks read no file in the repository.

```console
claude plugin marketplace add MihaiBojin/agent-plugins
claude plugin install worktrees@mihaibojin
```

```console
codex plugin marketplace add MihaiBojin/agent-plugins
codex plugin add worktrees@mihaibojin
```

`CLAUDE_CONFIG_DIR` and `CODEX_HOME` name another directory than `~/.claude`
and `~/.codex`.

The checks cover the plugin, not permissions. `/worktrees:preflight` checks
those, even when the CLI reports every check as `ok`. In Codex it installs the
bundled [permission rules](../../plugin/skills/preflight/worktrees.rules) into
`${CODEX_HOME:-$HOME/.codex}/rules/worktrees.rules`.

The skill prepares a candidate with missing rules appended and the
denials earlier bundles shipped removed, preserves other rules and comments, and validates it with `codex execpolicy check`.
It shows the target and additions before asking to install them. Existing
`prompt` or `forbidden` decisions remain in effect where they match; an
allow rule cannot override them. Restart Codex after installation.

## Shell plugin

The fish and zsh plugins export `WORKTREES_PLUGIN_VERSION`. The check
answers for the shell `gw check config` runs in, as `gw version` does: an
agent's shell inherits the variable from the shell that started its client.

## JSON

```json
{
  "checks": [
    {"name": "forge-cli", "status": "ok", "detail": "gh is signed in to github.com", "fix": null}
  ],
  "lastSync": {"refs": null, "forge": null},
  "head": {"ref": "refs/remotes/origin/main", "source": "remote"}
}
```

The checks come in the order above. `fix` is null for `ok` and `skipped`.
