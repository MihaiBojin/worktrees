---
name: fast-forward
description: >
  Use when the user asks to bring a branch up to date with main or the head
  branch, rebase it onto the head branch, fast-forward it, move on from a
  merged or partly merged branch, or finish a rebase that gw fast-forward
  stopped at.
argument-hint: "[NAME] [--from BRANCH|SHA]"
allowed-tools:
  - Bash(gw fast-forward:*)
  - Bash(git status:*)
  - Bash(git diff:*)
  - Bash(git log:*)
  - Bash(git show:*)
  - Bash(git add:*)
  - Read
  - Edit
  - AskUserQuestion
---

# Bring a branch level with the head ref

The `gw` CLI decides what happens to the branch. This skill resolves the
conflicts its rebase stops at. `gw` comes from `uv tool install
git-worktrees`; if it is missing, report that and stop. Work in the checkout
the user is in.

`gwff` is a shell plugin function that runs `gw fast-forward`. An agent's
shell has no plugin functions, so call the binary.

## Run it

```sh
gw fast-forward --autostash --json
```

`--autostash` carries uncommitted changes across through git's own
autostash; pass it every time, without asking.

In Codex, `$ARGUMENTS` means the arguments supplied with the skill. They
pass through, quoted for the shell: `gw fast-forward 'NAME' --from 'REF'
--autostash --json` names the branch a finished one moves to and where it
starts. The CLI refuses both on a branch that is not finished.

Read stdout, stderr and the exit status.

- Exit 0: the branch is level. Report the result.
- Exit 1 with `"result": "conflict"` on stdout: resolve it, below.
- Exit 1 with `"result": "stash-conflict"`: the branch moved, and the
  uncommitted changes it carried did not re-apply. The files in `paths` hold
  conflict markers between those changes and the new code, and `stash` names
  the entry that still holds the changes as they were. Report both, with
  `git stash apply STASH` as the way back. The changes are the user's own
  work: resolve the markers only when the user asks, and never drop the
  entry. The commits are level, so report `pushed` or `unpushed` as for
  exit 0.
- Any other non-zero exit leaves stdout empty. That is a refusal, and the
  branch is unchanged. Report stderr as the CLI wrote it and stop. Do not
  work around it with `git rebase`, `git merge`, `git switch` or `git stash`.
  A refusal whose last line is `Run: WORKTREES_OFFLINE=1 ...` means the
  fetch or the forge query failed. Report it; never set `WORKTREES_OFFLINE`
  yourself, since the run it skips is the one that sees a merge made a
  moment ago.

A `conflict` from the first run of a request is a rebase that was stopped
before you ran anything, perhaps one the user paused in `git rebase -i`.
Show its `stopped_at`, `subject` and `paths`, and ask before resolving or
continuing it. Continue on your own only a rebase this request started.

The command fetches once the last fetch is `WORKTREES_SYNC_TTL` seconds old,
and whenever the forge names a merge the head ref lacks. On the head branch,
after a merge, run `gw sync` first so it sees the remote's tip. Under `WORKTREES_OFFLINE`, when `lastSync.refs` is null or more than
10 minutes old after the run, say the head ref can be behind the remote. Do
not run `gw sync` yourself.

The result's fields:

- `result`: `current`, `fast-forwarded`, `rebased`, `rotated`, `conflict` or `stash-conflict`
- `branch`, `sha`: the branch checked out now and its commit
- `base`: what it was brought level with
- `previous`, `previous_sha`: the branch and commit before the run
- `ahead`, `behind`: its own commits after, the head ref's it lacked before
- `proof`, `why`: how a rotated branch, or its merged part, was proved
- `boundary`, `carried`: a rotated branch's last merged commit, and the commits after it replayed onto the new one
- `adopted`: the remote copy, its commits rewritten elsewhere, the branch moved to; empty otherwise
- `stopped_at`, `subject`: the commit the rebase stopped at
- `paths`: files with conflicts, relative to the top level
- `stash`: the stash entry holding changes that did not re-apply
- `stashes`: a partly merged, rotated or `adopted` branch's stashes, each with `sha`, `subject`, `after`, true for one made after the merged part, `moved`, the copy such a stash moved to, and `kept`, why one did not move
- `retargeted`: the open review whose base the run moved to the head branch, with `number`, `url`, `from` and `to`; empty otherwise
- `rescued`: the commits a merged branch gained after its merge, with `from`, the new `branch`, `commits`, the `url` of the review opened for them, and `kept`, why something was left; empty otherwise
- `pushed`, `unpushed`: the commit the run pushed to the branch's remote copy, or why a push that was due did not happen

The command writes to the forge and the remote in one case: the branch's
open review still targets a branch whose own review merged. It moves that
review's base to the head branch and, once the branch is level, pushes it
under a lease. Report `retargeted` and `pushed` as done. Report a `rescued`
entry every time: its `url` is a review opened for commits the user has not
seen as a review, and a `kept` there, or an `unpushed`, is something only
the user can settle. Never push for it yourself.

## Resolve a conflict

The rebase is replaying `stopped_at` onto the head ref's work. In each file
in `paths`, the side above `=======` is the head ref plus the commits already
replayed; the side below is `stopped_at`. Under `merge.conflictStyle` diff3
or zdiff3, the lines after `|||||||` are what both sides started from.

For each path:

1. Read the file, every conflicted hunk of it.
2. Find what each side meant. `git show STOPPED_AT -- PATH` shows the
   branch's change; `git log -p PREVIOUS_SHA..BASE -- PATH` shows what the
   head ref changed there since the branch left it.
3. Edit the file so it carries both changes, and remove every marker. When
   the two sides want incompatible things and the code and commit messages
   do not say which wins, ask the user rather than pick one.
4. `git add PATH`, naming only paths from `paths`. Never `git add -A`,
   `git add .` or `git add -u`: untracked files can sit in the checkout
   during a rebase, and those would sweep them into a rewritten commit.

When every path is staged, continue the rebase:

```sh
gw fast-forward --continue --json
```

It runs `git rebase --continue` with an editor that keeps each commit's
message, then reports as a plain run does. A new `conflict` is the next
commit stopping: repeat. `current` means it finished.

A `conflict` with `paths: []` after `--continue` means git stopped without
leaving conflicts, as a failing hook does: report the `git rebase
--continue exited` lines from stderr and stop with the rebase in progress.
`git rebase --abort` puts the branch back at `previous_sha`; it is the
user's to run, since the user's rules may deny `git rebase` to the agent.
Never run `git rebase` yourself, and never take one side of a file
wholesale, as `git checkout --ours` or `--theirs` does, without telling the
user that is what you did.

## Report what happened

Name the branch and its commit before and after. For `rotated`, say the
finished branch is kept as it was, how it was proved finished, and the new
branch's name; the new branch has no upstream until it is pushed. With
`carried` above zero, say that the commits up to `boundary` were merged and
the `carried` ones after it moved to the new branch. For `rebased` with
`carried` above zero, say that the commits up to `boundary` were already in
the head branch, merged through another branch's request, and were dropped.
With `adopted` set, say the branch moved to that remote copy, the same
commits committed again elsewhere, as GitHub does to a stacked pull
request's branch when the one below it merges. When `base` is that copy
rather than the head ref, say the branch still lacks the head branch's newer
commits, and that running this again rebases it onto them.
List `stashes` made after the merged part. Each `moved` one is on the branch
holding the commits now, under the sha in `moved`. Give each `kept` reason,
and its `sha` for `git stash apply`: after a rebase in place, a kept stash
matches no branch. For a rebase that
stopped, list each commit it stopped at with its subject, and for each file,
what each side changed and how the two were combined.

## Push

A branch that needs pushing goes with `gw push`, which decides between a
new branch and a leased push over the remote copy:

```sh
gw push --json
```

After a `rebased` result on a branch the remote already has, push it so its
open request shows the rebased commits. After a rotation, run it when the
user asked for the new branch to be pushed. The client asks before it runs
unless the user's own rules allow it. A refusal exits 3 with `refused` set
and the commits it found on stderr. `merged` means the branch
still carries commits the head branch merged, and running this skill again
drops them. `remote-only` means the remote copy holds commits this branch
lacks: when they are only older versions of its own, replace them as
[ship-it](../ship-it/SKILL.md#replacing-the-remote-copy) describes, without
asking; otherwise report them. Never push with `git push` instead.
