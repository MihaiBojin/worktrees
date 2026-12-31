# The rules ship-it needs

A plugin cannot grant its own skill the right to push or merge, in either
client, so these rules go in the user's own configuration, once. ship-it
checks for them before it starts and names any that are missing; it never
writes them.

Each rule matches a command's prefix, so a rule for `gw push` also admits a
trailing `--replace`. The skill passes that flag only after it has found the
work of every commit it replaces in the branch or the head branch, and never
`--force`; `tests/test_plugin.py` checks its commands. Every branch push in ship-it goes through
`gw push`, which refuses one that would delete a commit only the remote
holds, without `--replace`, or bring back commits the head branch merged, and every rebase
through `gw fast-forward`, and every merge through `gw merge`. The rules
are allow rules only. Both clients allow ordinary `git push` commands for
publication authorized by the user and repository policy. Raw pushes,
rebases and merges do not run the checks in `gw push`, `gw fast-forward`
and `gw merge`; any deny rule for them comes from the user's own
configuration.

`gw merge` checks labels for both forges. It merges one GitLab MR or the GitHub pull
requests it names, a stack bottom first, each only once its head and CI are
checked. ship-it passes the reviewed head of a single one with
`--match-head-commit`. It always
requests squash, and accepts no rule bypass or arbitrary API payload. The rule admits only this command; it grants no
general `gh api` permission. `gw stack-link --base` reads the parent branch
for a new pull request. `gw stack-link NUMBER` links its open parents.
Install the CLI version that provides `gw merge` and `gw stack-link --base` along
with the updated plugin. A plugin update alone does not update the CLI.

The shared rules allow `gw q scope`, `gw q label`, `gw q run` and its
older spelling `gw q merge`.
They grant no `gw q repos allow` permission. Older client settings can
still allow direct GitLab merges. Both skills submit through gw.

`gw ci-retry` reruns GitHub jobs that got no runner. It takes a pull request
number, or a commit and a workflow, and never reruns a job that ran a step.

With `--update=merge`, the skill needs `gw update --json` and
`gw update --continue --json` to merge the review target and commit a
resolved conflict. It publishes through `gw push --ff-only --json`.
Aborting an update requires the user to authorize that action separately.

## Exact release tags

A review that changes a project version on the release branch under
`release_tag_by: user` also needs permission
to run `release-tag publish`, the command release plugin 0.21.0 and later
ship. Read the installed `release:tag` skill for how the client finds it.
`release-tag permissions codex` or `release-tag permissions claude` prints
the rule, which names no plugin version. In Codex, validate the exact
command against the active rules with
`codex execpolicy check --resolve-host-executables`. In Claude Code, check
the rule against the active allow and deny rules. Confirm that client,
user and repository policy permit signing and publishing these exact
tags. An allowed wrapper cannot override a prohibition on tag publication.

The user's approval for the checkout is a separate gate: `"tag": true` under
the main checkout's path in `release.json`, in `~/.claude` or the Codex home.
The helper's `impact` reports it as `approved`, and `publish` refuses without
it. `release_tag_by: user` comes from the repository and is not that approval.

A missing permission or approval blocks an opted-in release merge. The user can invoke
`release:preflight` explicitly to review the rule for `release-tag`
and approve installation. Ship-it never edits permissions or adds a general
Node or Git push allowance itself. Its release flow uses the checked publisher
even when the user has permission to push directly.
An older release plugin has no `release-tag`. Its helper prints a rule for
one version's path, so recheck that path after each update.

## Claude Code

[`preflight/rules.json`](../preflight/rules.json) holds them, for
`permissions.allow` in `~/.claude/settings.json`.
`/worktrees:preflight` adds the missing ones after showing them. The allow rules are what lets a merge
through auto mode, whose classifier otherwise blocks merging a pull request
no human approved; a skill's own `allowed-tools` lasts only the turn that
invoked it.

No allow rule or skill overrides a deny rule the user adds, and a deny
rule matches past a leading assignment, so a user's `Bash(git rebase *)`
refuses `GIT_EDITOR=true git rebase --continue` too:
`gw fast-forward --continue` runs it instead.

## Codex

Codex allow rules permit matching commands outside its sandbox without
asking, subject to other policy restrictions. A sandbox that blocks network
access or keeps `.git` read-only needs these rules for fetches and Git
writes, including writes to a linked worktree's shared Git directory.

[`preflight/worktrees.rules`](../preflight/worktrees.rules) holds the Codex
rules. In Codex, `/worktrees:preflight` adds them under
`${CODEX_HOME:-$HOME/.codex}/rules/worktrees.rules`.
The skill prepares a merged file, validates it with `codex execpolicy check`,
and shows additions and the retired denials earlier bundles shipped
before asking to copy it.
Custom rules stay in place, and the strictest matching decision wins. Restart Codex after
installation.

A Codex rule matches whole words from the start of the command. Allowing
`git push` covers every trailing argument, including tag refs and leased
pushes. Rewriting remote history still needs user authorization. The
checked `gw` commands are allowed; their child processes are not separate
tool requests.

Codex applies the strictest matching decision, so a user's own `prompt` or
`forbidden` rule wins over these allow rules. Verify the installed rules
without running a push or merge:

```sh
codex execpolicy check --rules ~/.codex/rules/worktrees.rules -- git push origin main
codex execpolicy check --rules ~/.codex/rules/worktrees.rules -- gw merge NUMBER --json
```

Both results must report `"decision":"allow"`. Include every active
rule file with another `--rules` argument when testing combined policy.

[Codex rules](https://developers.openai.com/codex/rules) control command
requests outside the sandbox; they do not inspect arbitrary programs or
scripts. A prefix such as `git -C PATH push` does not match `git push`.
Aliases, other API clients and scripts can also fall outside these rules.
An unmatched command follows the client's remaining policy; a prompt is
not guaranteed. The `gw push` allow rule also admits `--replace`, which
the skills use only after a check that these prefix rules cannot enforce. Keep the sandbox and approval policy in place; do not
treat these rules as complete enforcement of every operation an agent can
perform.
