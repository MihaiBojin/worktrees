# worktrees, as an agent plugin

Seven skills for Claude Code and Codex over the worktrees CLI. Each is
`/worktrees:NAME` in Claude Code and `$worktrees:NAME` in Codex, and an agent
reaches for one on its own when a task matches its description, except
`preflight`, which runs only when you call it.

| skill | does |
| --- | --- |
| `fast-forward` | brings this branch level with the head branch, through each rebase conflict |
| `ci-checks` | reads a pull request's checks as JSON, and waits for them |
| [`queued`](skills/queued/SKILL.md) | processes labeled GitHub and GitLab reviews, repairs CI failures and flags changes that need human judgment |
| `describe-pr` | checks a pull request's title and body against its diff, and fixes them |
| `ship-it` | commits, pushes, opens the pull request, fixes CI and merges, unassisted, for this checkout or the branches it is given; or ships the open pull requests it is given. Pushes to the head branch where the repository uses no pull requests |
| `prune` | removes the worktrees and branches the CLI proves finished, after asking |
| `preflight` | reports what `gw check config` finds, and adds the permission rules `ship-it` needs, after asking |

## A session and its worktree

The skills work on branches, pull requests and merges in the checkout the
session runs in. None of them creates a worktree. The client creates the
session's worktree (`claude --worktree`, `EnterWorktree`,
`codex --worktree`), or a person does with `gw add` before the session
starts. One worktree holds one branch after another: ship a branch, start
the next with `gw branch create` or `git switch --create`, and ship several at once with
`ship-it BRANCH ...`, which switches the worktree to each in turn.

A hook in each client hands every session [these rules](session.md) when it
starts. A session keeps one worktree per repository and works on one
branch at a time in it, starting the next branch there even while the last
one's pull request waits. Each change starts from the latest head branch,
after a `gw sync`, and the session reads again what changed there since it
last looked. A failing test, check or build that the session finds gets its
own pull request and a decision record, also when it is older than the
session's change. It creates a worktree only in a repository where
it has none before its first change there, or when another session is
working in its own: uncommitted changes it did not make, or another
process's lock. In Claude Code it makes one with `EnterWorktree` or
`gw add`; in Codex it asks for a session started with `codex --worktree`.
The hook needs
`jq`, and Codex asks you to review and trust it before it runs.

## Install

The plugin is listed in the `mihaibojin` marketplace, pinned to a release
of this repository.

Claude Code:

```shell
claude plugin marketplace add MihaiBojin/agent-plugins
claude plugin install worktrees@mihaibojin
```

Codex:

```shell
codex plugin marketplace add MihaiBojin/agent-plugins
codex plugin add worktrees@mihaibojin
```

This repository is a marketplace of its own too, named `worktrees`, whose
one entry is `./plugin` on `main`, so it can be ahead of the released CLI:

```shell
claude plugin marketplace add MihaiBojin/worktrees
claude plugin install worktrees@worktrees
```

```shell
codex plugin marketplace add MihaiBojin/worktrees
codex plugin add worktrees@worktrees
```

## Requirements

Install the CLI from the same release:

```console
uv tool install git-worktrees
```

The skills need `jq`, and `gh` or `glab` signed in for the forge the remote
is on. The plugin installs none of them. Skills call `gw` from `$PATH`.

## Works with

Every skill runs without these plugins. Each adds a step when it is installed.

| Plugin | What it adds | Checked against |
| --- | --- | --- |
| [release](https://github.com/releasetools/agent-plugins/tree/main/plugins/release#readme) | `ship-it` writes the change's release note with `release:write`. Under `release_tag_by: user` it publishes tags with `release:tag`, which needs 0.19.0 or newer | 0.14.0 |
| [technical-writer](https://github.com/MihaiBojin/agent-plugins/tree/main/plugins/technical-writer#readme) | `describe-pr` and `ship-it` write the title and the body with `write-pr-description` | 0.7.2 |

## What runs without asking

Each skill pre-approves the reads it makes, `gw sync` and `gw branch create`.
Three go further, because the extra step is the skill's job: `describe-pr`
edits a pull request's title and body, `fast-forward` runs
`gw fast-forward` and its conflict loop, and `ship-it` commits, pushes,
opens and edits the pull request, reruns CI and merges. No skill
pre-approves a removal, and outside `ship-it` nothing pre-approves a merge,
a push or a CI rerun: those follow the client's permission rules. Every branch push in a skill
goes through `gw push`, which refuses one that would delete a commit only
the remote holds or bring back commits the head branch merged. The shared
rules allow ordinary `git push` for authorized publication under repository
policy. [The permission rules](skills/ship-it/rights.md) are allow rules
only; any deny rule comes from your own configuration.

A skill's own pre-approval does not reach far enough for `ship-it`. In
Claude Code it lasts only the turn that invoked the skill, and auto mode
blocks merging a pull request no human approved; in Codex a skill has none,
and the sandbox has no network and a read-only `.git`. Neither client lets a
plugin grant more, so [the rules ship-it needs](skills/ship-it/rights.md)
go in your own Claude Code settings or Codex rules, once. `ship-it` checks
for them before it starts and names any that are missing.
`/worktrees:preflight` runs `gw check config --json`, reports every check, and adds
the missing rules to `~/.claude/settings.json` or to your Codex rules, after
asking. It writes no file in the repository.

## CI

`gw check ci --json` prints one snapshot: the review's identity, every check with
its link, and one `checksState`. `gw check ci --wait` returns once no check is
running, so an agent waiting on CI reads one result rather than one per
poll. For a failing check the skill reads only the failing part of that
job's log.

`gw ci-retry NUMBER --wait --json` reruns GitHub jobs that no runner picked
up, 15 minutes to 4 hours apart, for up to 24 hours. `ship-it` runs it in the
background and merges when the checks pass. A failing test is never rerun.

## Process queued reviews

Allow a target on one worker with `gw q repos allow HOST/OWNER/REPO`.
In the target checkout, use `gw q label NUMBER --queued` for one review or
`gw q label --all --queued` for all open reviews. Run `gw q scope --mine`
to find your own reviews across repositories without enrolling them.

| Action | Claude Code | Codex |
| --- | --- | --- |
| Publish and queue this change | `/worktrees:ship-it --queued` | `$worktrees:ship-it --queued` |
| Process the queue once | `/worktrees:queued once` | `$worktrees:queued once` |
| Watch every five minutes | `/worktrees:queued loop 5m` | `$worktrees:queued loop 5m` |
| Request a client schedule | `/worktrees:queued schedule 5m` | `$worktrees:queued schedule 5m` |

A watch lasts for the session. A schedule needs a client scheduler.
[The queue](../docs/commands/q.md) checks the account, labels, ancestry
and CI. The skill handles conflicts and failures and flags possible logic
changes with `worktrees:askahuman`. For immediate GitHub requests such as
"merge this PR" or "merge all PRs in this repo", the skill uses
[merge-ready](../docs/commands/merge-ready.md) with the requested scope.

## Pull request descriptions

The title and body become the squash commit, so [one format](skills/describe-pr/format.md)
serves both: an imperative title in the history's convention, then one line
per change a reader can see in the diff. Every line has to be supported by
the diff, the commits or a linked issue. The skill changes only lines that
are wrong or missing, keeps `release-note` blocks, issue keywords and
harness footers as they were, and says in its reply what it changed.

## Ship it

`--queued` stops after applying `worktrees:queued` and `worktrees:shipit`.
The worker posts a pickup comment with the head SHA when it accepts the
review. Ordinary shipping adds only `worktrees:shipit` before merging.
Both paths honor `worktrees:donotmerge` and `worktrees:askahuman`.

`/worktrees:ship-it` takes the change in the checkout from uncommitted work
to a merged pull request, and asking for it approves every step for that
change: a branch off the head branch when you stand on it, commits by path,
`gw fast-forward --autostash`, `gw push`, the pull request and
its description, a release note through `release:write` when the release
plugin is installed, the CI fixes, and the merge. With `--update=merge`,
`gw update` brings in the review target and `gw push --ff-only` publishes
without rewriting branch history.

It pushes to the head branch, with no pull request, when
`.releasetools.yaml` on the remote head branch lists `merge-by-pull-request`
under `conventions.except`, which `gw push` requires too.
It runs the repository's own checks first, since no CI has seen the commits,
then fast-forwards the head branch, runs `gw push` and reports the CI runs the
push started. `--hold-merge` stops before the fast-forward. Pull requests
named by number still merge as pull requests.

After a merge it deletes the local branches it merged, through
`gw branch prune`, and leaves the worktree on a detached HEAD at the head
branch, ready for `gw branch create`. No bundled rule covers that deletion,
so your client may ask.

`/worktrees:ship-it fix-parser add-tests` does the same for each branch, one
after another, switching this worktree to each. A branch checked out in
another worktree is being worked on there: it is reported and left alone.
In the main checkout it switches back to the head branch after each push. On a
head branch that holds commits its remote does not, it starts the branch on
them, ships it, then puts the head branch back where its remote is and
prints the command that undoes that.

On GitHub, `ship-it` stacks dependent pull requests by default, even when
you name only the child or use `--hold-merge`. Before rebasing a new branch,
`gw stack-link --base` finds the nearest open parent in its history.
For new and existing pull requests, `gw stack-link NUMBER` follows the
base branches and creates or extends the native stack. It leaves independent
pull requests alone. A child waits for any open parent outside the requested
merge. On GitLab, a merge request targets the named branch it builds on.

`/worktrees:ship-it 41 42` ships open pull requests instead, one at a time
and a stack bottom first. Asking approves pushing fixes to each one's
branch, correcting its description and merging it once green, fixing each
on its branch in this worktree. A pull request
stacked on one that did not merge in the same run is not merged.

It always squashes on GitHub and GitLab, keeping GitHub's ` (#NN)` subject
and the commit trailers from `gw check ci`'s `pr.trailers`. Null trailers
stop the merge. GitHub merges use `gw merge`, which merges a native stack, or
several pull requests, in one command. A `head-moved` result requires fresh CI on
that SHA and a message rebuilt from that snapshot's trailers before one
retry; a second movement stops that PR. It never
uses `--admin`, `--auto` or `--delete-branch`, and reports a merge queue's
entry as queued, never as merged. It stops and reports where a person has
to decide, such as a conflict whose sides want incompatible things, a push
the lease rejects or a blocked merge. When it fixed CI, the pull request
carries an auto-resolution block, one row per problem, which the squash
message leaves out. The report ends with one row per problem: the pull
request, what was wrong, what fixed it. `--hold-merge` does everything but
the merge, and prints the one `gw merge` or `glab` command that makes it with the
prepared subject and body. It also holds release tags.

`release_tag_by`, under `release:` in the repository's
`.releasetools.yaml`, sets the publication owner.

| `release_tag_by` | After a confirmed merge onto the release branch |
| --- | --- |
| `user` | `release:tag` publishes signed tags for version changes at each landed commit. Release plugin 0.19.0 checks the prospective merge. Its scoped publisher permission and your approval of the checkout in `release.json` are needed when a version changes. |
| unset | A release requires a separate request. |
| `github` or `ci` | A workflow owns the tag. Shipping neither tags nor dispatches a release. |

If a batch stops, shipping passes the confirmed commits to the publisher.
Queued reviews wait for forge confirmation. A publication retry reads the
merged review and uses its original commit. The release [permission guide](skills/ship-it/rights.md#exact-release-tags)
describes setup for an opted-in repository.

## Cleanup

The prune skill reads `gw prune --json` and `gw branch status --json`. Both
sync first once the last sync is a minute old, unless `WORKTREES_OFFLINE` is
set. If remote state is still never synced or older than 10 minutes, it asks
whether to run `gw sync`; it runs sync only on your answer. A previous
approval or refusal remains in force for that cleanup.

It lists eligible worktrees and loose branches, with proofs, and shows empty
and stash-blocked rows separately. Ignored-file blockers remain visible.
Those categories need explicit approval. `--yes` grants no deletion
permission, and the plugin never targets its current checkout.

After you choose, each worktree goes through `command gw remove` with its
exact quoted JSON path and only its approved `--delete` values. Selected
loose branches follow through `command gw branch prune`. Both commands
reassess first and can refuse a target that changed. The skill retains
target exclusions and category choices across a refresh.

The report distinguishes checkout removal, branch deletion and stash
outcomes, including partial failures. It keeps the CLI's exact restore
commands. Branch restore recreates a ref, not a worktree directory. Stash
restore remains possible until Git garbage collection prunes its unreachable
commit. Ignored files cannot be restored.

The plugin uses CLI proof and protections. It does not delete remote branches
or bypass a refusal with raw Git deletion or filesystem removal.

## Fast-forward

The fast-forward skill runs `gw fast-forward --json`, which is what the
shell plugin's `gwff` runs; an agent's shell has no plugin functions, so it
calls the binary. Arguments to `/worktrees:fast-forward` pass through, so
`/worktrees:fast-forward next-parser --from release-1.2` names the branch a
finished one moves to and where it starts. The ship-it skill runs it in the
checkout holding the head branch once its pull requests land.

The CLI decides what happens: fast-forward, rebase, or a new branch when
this one is already merged. When the rebase stops, the skill reads each
conflicted file and what each side changed, edits the file to carry both,
`git add`s it and runs `gw fast-forward --continue`, until the branch is
level. It asks you when the two sides
cannot both be kept, and before touching a rebase that was already stopped
when it started, such as one paused in `git rebase -i`. It stages only the
conflicted files. It reports each commit the rebase stopped at and how each
file was resolved.

Those commands, `git status`, `git diff`, `git log` and `git show` run
without a permission prompt. The skill runs no `git rebase` itself:
`git rebase --abort` is yours to run, and it never skips a commit. A refusal
from the CLI, such as uncommitted changes, is reported and not worked
around.

## Versions

The plugin carries the version of the release it ships in.
`scripts/bump_version.py` writes it into `.claude-plugin/plugin.json`,
`.codex-plugin/plugin.json` and `plugin.json` along with every other copy, so
a client sees an update whenever the marketplace moves to a newer tag.
`plugin.json` is the [Agent Plugins](https://agent-plugins.org) manifest and
declares `extensions.com.openai.hooks`. Codex reads this manifest first.
Both manifests point to `./hooks/codex.json`. In the Codex CLI, open
`/hooks` to review the Worktrees startup hook and trust it before use.
