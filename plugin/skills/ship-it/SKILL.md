---
name: ship-it
description: >
  Take a change to a merged pull request or merge request, unassisted. With
  no arguments, the change in this checkout from uncommitted work: commit,
  bring the branch level with the head branch, push and open the review.
  With branch names, the same for each branch, switching this worktree to
  each in turn. With numbers, those open reviews, a stack bottom first. Then fix
  failing CI, merge, and report what was fixed. In a repository that uses no
  pull requests, push to the head branch instead. Use when the user asks to
  ship or land a change, a branch or a GitLab merge request. For existing
  GitHub PRs alone, use the queued skill unless the user names ship-it or
  needs its release or description steps. With --queued, label the review
  for the worker and return before CI or merge. With
  --hold-merge, stop before the merge and print the command that makes it.
argument-hint: "[NUMBER | BRANCH ...] [--hold-merge | --queued] [--update=merge]"
allowed-tools:
  - Bash(gw sync)
  - Bash(gw list --json)
  - Bash(gw branch create:*)
  - Bash(gw fast-forward:*)
  - Bash(gw update --json)
  - Bash(gw update --continue --json)
  - Bash(gw check:*)
  - Bash(gw ci-retry:*)
  - Bash(jq:*)
  - Bash(mktemp:*)
  - Bash(cat:*)
  - Bash(git status:*)
  - Bash(git diff:*)
  - Bash(git log:*)
  - Bash(git show:*)
  - Bash(git rev-parse:*)
  - Bash(git rev-list:*)
  - Bash(git range-diff:*)
  - Bash(git merge --ff-only:*)
  - Bash(git switch --create:*)
  - Bash(git switch --no-guess:*)
  - Bash(git add --:*)
  - Bash(git commit:*)
  - Bash(gw push)
  - Bash(gw push:*)
  - Bash(gh pr view:*)
  - Bash(gh pr diff:*)
  - Bash(gh pr create:*)
  - Bash(gh pr edit:*)
  - Bash(gw stack-link:*)
  - Bash(gw merge:*)
  - Bash(gh run list:*)
  - Bash(gh run view:*)
  - Bash(gh run rerun:*)
  - Bash(glab mr view:*)
  - Bash(glab mr diff:*)
  - Bash(glab mr create:*)
  - Bash(glab mr update:*)
  - Bash(gw q label:*)
  - Bash(glab ci trace:*)
  - Bash(glab ci retry:*)
  - Read
  - Edit
  - Write
---

# Ship a change, unassisted

In Codex, `$ARGUMENTS` means the arguments supplied with the skill. Each
number, or `#` and a number, is an open review to ship, and any other word a
branch. With neither, the change is the one in this checkout.
Parse `--update=merge` before selecting branches or starting a rebase.
It selects `gw update --json` for every review-branch update and
`gw push --ff-only --json` for every push, including retries after CI,
stack linking and a finished parent. Keep this choice for the entire run.
A user's rule denying raw `git rebase` applies to that command. Check
authorization for `gw fast-forward` independently. Select merge mode
when the user explicitly requires updates that preserve branch history.
Read `--queued` before any write. It authorizes only publication through
the [queue labels](#queue-labels). Reject it with `--hold-merge`, direct
publication or a release needing signed tags. Never infer permission to
rewrite remote history beyond [step 4's checked replacement](#replacing-the-remote-copy). `--hold-merge` holds both the merge and release publication.

The user invoking this skill approves every step below for what it ships.
For this checkout's change, that is the branch, the commits, the pushes,
the review and its description, the CI fixes and the merge, and the same
for each named branch. In a repository that publishes [straight to the
head branch](#straight-to-the-head-branch), it is the fast-forward push of
that branch instead of the review and its merge. For each named review, it
is the fixes pushed to its branch, its description and its merge.
In a repository whose
`.releasetools.yaml` sets `release_tag_by: user` under `release:`,
shipping includes exact signed version tags
for the confirmed release commits this run lands. Older missing releases and
floating tags need separate authorization. The invocation approves deleting the local
branches this run merges, as step 10 does. It approves no other branch or
review, no removed worktree, no admin bypass, no deleted remote branch, no
disabled check. Do not ask for routine
steps. Where a skill this one follows would ask the user, take the safe
default below or stop and report.

`gw` comes from `uv tool install git-worktrees`. If it is missing, report
that and stop. Check `gw q label --help` and `gw merge --help` for both
forges. Before shipping a GitHub review, also check `gw stack-link --help`
for `--base`. If any command or required flag is
missing, report that the CLI needs updating and stop.

Keep a record as you go, one row per problem: the review, what was wrong,
what fixed it and the commit that carries it. It is the report at the end,
and the rows CI raised become the auto-resolution block.

## 0. The rights it needs

A plugin cannot grant its own skill the right to push or merge. Read
[the rules ship-it needs](rights.md) and the client's configuration:

- Claude Code: the rules in [rules.json](../preflight/rules.json), against
  `permissions.allow` in `~/.claude/settings.json`,
  the project's `.claude/settings.json` and `.claude/settings.local.json`.
- Codex: the `.rules` files in `~/.codex/rules/` and, once the project is
  trusted, its `.codex/rules/`.

When any rule is missing, name the missing lines and the file they go in
once, in your reply, then go on. In Claude Code, add that
`/worktrees:preflight` writes them.
The client will ask before each command those rules would have covered.
Never edit those files yourself.

## Which change

With no arguments, work in the checkout the user is in, from step 1.

Each named branch goes through steps 2 to 10 on its own, one after another
in this worktree. Step 2 commits the branch this worktree is on; then
switch to the next:

```sh
git switch --no-guess 'BRANCH'
```

If only the remote has the branch, `gw sync` and then
`git branch 'BRANCH' refs/remotes/REMOTE/BRANCH` first. A branch neither
this clone nor the remote has is a blocker. git refuses a branch checked out
in another worktree: it is being worked on there, so report it and go on to
the next. Committing, levelling, pushing and fixing need the branch checked
out; the review, CI and the merge do not. In the main checkout, switch
back to the head branch after each push, `git switch --no-guess
'HEAD_BRANCH'`, so it is never left on another branch. Naming the head branch is the same as no argument in the checkout that
holds it.

Stack dependent GitHub pull requests by default, including a single branch,
an existing review and `--hold-merge`. Link the parents even when the user
named only the child. Linking gives no permission to merge those parents.

With `--queued`, skip directly to [queue labels](#queue-labels) for
numbered reviews or stop there after steps 1 to 6 for branches.

Named branches that build on each other ship as a stack. A branch builds
on another named branch when its history holds that branch's tip and that
branch is not merged. Take the stack bottom first through steps 2 to 6,
each branch above opening its review on the one below as step 5 says, then
bottom first through steps 7 and 8, one `gw merge` call for them all in
step 9, as with numbers below, and step 10. Once a branch's review is open on the
one below, `gw fast-forward` levels it with that branch rather than the
head branch.

On GitHub with numbers, each review goes through steps 7 and 8 on its own, in the
order given, a stack bottom first. Step 9 then merges every one that is
ready with one `gw merge` call naming them all, in that order. `gw merge`
merges them one after another, a native stack in one call on its highest
member, reads the next review again after each merge, and stops at the
first that does not merge. Never call `gw merge` once per review in a loop
of your own, and never wrap it in a script.

Before step 9, check the reviews below each candidate. On GitHub, read
the state of every member before this number in `pull_requests`. Include
a child only if each open parent is in scope and ready in the same merge
call. On GitLab, wait for the parent to merge first. Report which parent
each excluded child awaits. A queued or pending merge leaves the child waiting.

One whose `pr.baseRef` is still the branch of a review this run merged
would land on that finished branch: the forge moves the base itself only
when the merged branch is deleted, and GitHub only for a native stack
otherwise. `gw merge` refuses it and stops there. Switch to its branch as a
[named branch](#which-change) does and run steps 3 and 4 there using the selected update mode. In default mode, `gw fast-forward`
moves the base to the head branch, drops the merged commits and pushes the
branch; then read the review again, take it from step 7, and make one
`gw merge` call for it and the reviews after it.

## Straight to the head branch

Named reviews skip this section. For this checkout's change or a named
branch, read the repository's policy before step 1:

```sh
gw sync
git show 'refs/remotes/REMOTE/HEAD_BRANCH:.releasetools.yaml'
```

`REMOTE` and `HEAD_BRANCH` come from `head.ref` in `gw list --json`.
`merge-by-pull-request` in the `conventions.except` list says the repository
uses no pull requests: take the steps below. Without it, or without the
file, the change goes through a review, from step 1. Read the list from that
remote ref, as `gw push` does, and never from the working tree or the
branch, so a change cannot exempt itself.

A branch that already has an open review, and a user who asks for a
review, take the review too. Never use the steps below to get past a
refused review or merge.

1. On the head branch, skip step 1 of the review route: run
   `gw fast-forward --autostash --json`, then commit there as step 2 does.
   When the head branch holds commits its remote does not, leave out the
   `gw fast-forward`. Those commits are part of what the push publishes, so
   name them in the outcome. On any other branch, run steps 2 and 3.
2. When the agent has the `release:write` skill, run it without a review
   and commit the changelog entry it writes. Its note has no pull request
   to go in, so give it in the outcome.
3. Run every check the repository documents, on the committed tree. No CI
   has seen these commits, so a check that fails or cannot run is a blocker
   until it is fixed. Fix it as [fixing a failure](#fixing-a-failure) says.
4. Do step 9's version check, with the remote head branch's commit as
   `TARGET_SHA` and the commit to push as `HEAD_SHA`. What blocks a merge
   there blocks the push here.
5. Record both of those SHAs in full, as `OLD` and `NEW`. With
   `--hold-merge`, stop and print the commands that are left.
6. On another branch, fast-forward the head branch in the checkout that
   holds it, whose `PATH` step 10's lookup prints. With a null `path`, run
   `git switch --no-guess 'HEAD_BRANCH'` here and use this checkout:

   ```sh
   cd 'PATH' && git merge --ff-only 'NEW'
   ```

   First check there that `git rev-parse HEAD` prints `OLD`. Any other
   commit is work or a sync this run did not check: stop and report it. So
   is a merge git refuses. When Claude Code refuses git outside the
   worktree `EnterWorktree` opened, leave with `ExitWorktree` and `keep`,
   then run it again.
7. Push from that checkout:

   ```sh
   cd 'PATH' && gw push --json
   ```

   The change has landed when it exits 0 and `pushed` is `NEW`. A refusal
   or a rejection is a blocker: report it, and that `HEAD_BRANCH` in `PATH`
   is ahead of its remote. Never retry with `--replace` or `git push`.
8. On GitHub, read the runs the push started, a minute later when there are
   none yet. No run after that means the repository has no CI for a push:

   ```sh
   gh run list --commit 'NEW' --json databaseId,name,status,conclusion,url
   ```

   Read them again until all are finished. A failed run does not undo the
   push: report it with its URL, and ship a fix only as a new commit through
   these steps. Elsewhere, say that CI on the pushed commit was not read.
9. Go to step 10. Delete the branch it landed from as if a review had
   merged it. The receipts for publication are the pushed commits, oldest
   first, from `git rev-list --reverse --first-parent 'OLD..NEW'`, and need
   no forge readback.

Lead the outcome with the commits pushed and the branch they landed on.
Several named branches go through these steps one at a time, a branch
before the ones that build on it.

## 1. A branch of its own

```sh
gw list --json | jq -r '.head.ref // "" | sub("^refs/remotes/[^/]+/|^refs/heads/"; "")'
git rev-parse --abbrev-ref HEAD
```

A detached HEAD, printed as `HEAD`, is a blocker: report it. On the head
branch, see whether it holds commits its remote does not:

```sh
git log --oneline 'refs/remotes/REMOTE/HEAD_BRANCH..HEAD'
```

`REMOTE` is the default remote, as step 4 finds it. With none, bring the
head branch level first, then start a branch named from the change, short
and lowercase with hyphens:

```sh
gw fast-forward --autostash --json
gw branch create 'NAME' --json
```

The uncommitted work comes along, since both start at the same commit.

With some, those commits are the change. Note the commit the head branch is
at, then start the branch on it, which brings the commits and the
uncommitted work along:

```sh
git rev-parse HEAD
git switch --create 'NAME'
```

Step 3 replays the commits onto the head branch, and step 10 puts the head
branch back where its remote is.

## 2. Commit

Read `git status --short` and `git diff`. Commit the work that belongs to
this change by path, in commits the repository's history would recognise,
with its conventions and the trailers your harness asks for:

```sh
git add -- 'PATH' ...
git commit -m 'SUBJECT' -m 'BODY'
```

Never `git add -A`, `git add .` or `git add -u`, never `--no-verify`, and
never `--amend` a commit that is already pushed. A file you cannot assign to
the change, a secret and build output stay out of every commit; list them
in the outcome. A clean checkout with nothing to commit goes on to step 3.

## 3. Level with the head branch

On the GitHub review route, check for an open pull request before the first
update. A rebase can change the commits that identify a new branch's parent.

```sh
gh pr view 'BRANCH' --json number,state,url,baseRefName
```

Keep an open pull request's base. If GitHub reports no open pull request,
use the named parent identified before step 2 if there is one. Otherwise
find the base even when the user named no other branch.

```sh
gw stack-link --base --json
```

For a new pull request, use the named parent or the returned `base` in
step 5. If that branch differs from the head branch, go straight to step 4
and defer the update until the pull request is open. Stop on an API error
or ambiguous base. On GitLab, keep the named branch order.

With `--update=merge`, run:

```sh
gw update --json
```

For a conflict this invocation started, resolve the listed paths when the
intended result is clear, stage them by path, then run
`gw update --continue --json`. Stop on a refusal, an earlier operation or
an ambiguous resolution. Aborting requires separate user authorization.

With the default update mode, run:

```sh
gw fast-forward --autostash --json
```

Follow [the fast-forward skill](../fast-forward/SKILL.md) for each result,
with these defaults in place of its questions:

- A `conflict` on the first run is a rebase stopped before this skill ran:
  stop and report it, since it may be the user's.
- A `conflict` whose two sides want incompatible things, with nothing in
  the code or the commit messages to say which wins: stop with the rebase in
  progress, name both sides, and report it.
- A `stash-conflict`: stop and report `paths` and `stash`.
- A refusal: stop and report stderr as it is. Never set `WORKTREES_OFFLINE`.

A `rotated` result with `carried` 0 and nothing left uncommitted means the
change is already merged. Report that review. When resuming its publication,
verify the saved review through step 9's forge readback and continue at step 10.
Otherwise stop. For other results, ship the branch checked out now.

A `retargeted`, a `pushed` and a `rescued` in the result are rows for the
record. `rescued.url` is a review the command opened for commits the merged
branch below gained after its merge: name it in the outcome and leave it
open, since this run was not asked to ship it. A `rescued.kept` with no
`branch` means those commits could not be copied and the base did not move:
a blocker for this review. An `unpushed` is step 4's rejected push.

## 4. Push

With `--update=merge`, use this command and stop on any refusal:

```sh
gw push --ff-only --json
```

With the default mode, run:

```sh
gw push --json
```

It fetches the default remote and pushes the branch checked out, with
`--set-upstream` when the remote lacks it and under a lease otherwise.
`REMOTE`, in the other steps, is that remote: the remote in `gw list --json`'s
`head.ref`, such as `origin` in `refs/remotes/origin/main`. Exit 3 with
`refused` set means nothing was sent: `remote-only` means the remote copy holds
commits the branch lacks, `merged` that the branch still carries commits
the head branch merged. Run step 3 once for `merged`, then push again; a
second `merged` is a blocker, reported with the commits stderr lists. For
`remote-only`, go on with [replacing the remote copy](#replacing-the-remote-copy).
Exit 1 is a push git rejected: report it. Never push with `git push`.

### Replacing the remote copy

A rebase leaves the old versions of its commits on the remote, and `gw push`
cannot always tell that they are old. Replacing them is safe when their work
is in the branch: the push holds a lease, and GitHub shows it on the pull
request and keeps the old commits for a while. Do it without asking, in the
default update mode only, never with `--update=merge` or on the head branch.

First account for every commit stderr lists. `PREVIOUS` is `previous` in the
refused run's JSON:

```sh
git range-diff 'refs/remotes/REMOTE/HEAD_BRANCH..PREVIOUS' 'refs/remotes/REMOTE/HEAD_BRANCH..HEAD'
git show 'COMMIT'
```

A listed commit is accounted for when a commit of the branch or the head
branch carries its change, or when this run dropped the change on purpose.
A difference that comes from the new base or a resolved conflict is fine.
When all are accounted for, push:

```sh
gw push --replace --json
```

Its `previous` must be `PREVIOUS`. Any other commit means that somebody
pushed in between: account for the new commits too, and report any that the
push removed. Record the replacement with `PREVIOUS` in full, the commit
that restores the old copy.

A commit whose change is in neither place, such as another person's fix or a
merge with its own conflict resolution, is a reason to believe that work
would be lost. Do not replace it: that is a blocker, reported with the
commit and what is missing.

## 5. Open the review

```sh
gh pr view 'BRANCH' --json number,state,url,baseRefName
glab mr view 'BRANCH' --output json
```

A review that is open is the one to ship. A merged one with nothing new is
step 3's merged change. Otherwise open one with a
title and body that follow [the format](../describe-pr/format.md), the body
written to a file with the Write tool. When the agent has the
technical-writer plugin's `write-pr-description` skill, write the title and the
body with it. On GitHub use step 3's `BASE`. On GitLab use the named branch
below this one when they build on each other, otherwise the head branch.

```sh
gh pr create --base 'BASE' --head 'BRANCH' --title 'TITLE' --body-file FILE
glab mr create --target-branch 'BASE' --source-branch 'BRANCH' --title 'TITLE' --description "$(cat FILE)" --yes
```

Link every new or existing GitHub pull request by its number.

```sh
gw stack-link NUMBER --json
```

The command follows open parents, creates or extends the native stack and
leaves independent and linked pull requests alone. A refusal blocks this
branch. Report the reason and never fall back to a plain merge. If you
deferred step 3, run steps 3 and 4 now against the open review's base.
On GitLab, repeat those steps for a new stacked merge request.

Then run [the describe-pr skill](../describe-pr/SKILL.md) on it.

## 6. Release note

When the agent has the release plugin's `release:write` skill, run it for
this branch and review, then commit and push the changelog entry it writes,
as in steps 2 and 4. When it has not, say in one line that no release note
was written because the release plugin is not installed, and go on. The
note is optional, and organising it is the user's.

## Queue labels

Only for `--queued`, finish publishing all named branches first. For
existing numbered GitHub reviews, run step 5's stack link before marking
them. Apply both labels to the named reviews only.

```sh
gw q label NUMBER --queued --shipit --json
```

Check each result and both labels. Report each URL and **queued, pickup
unconfirmed**, or the exact refusal. Return immediately, including on an
error. Never start the worker, wait for CI, attempt a merge, tag a release
or clean up branches. The worker comments on the review when it accepts
a particular commit.

## 7. CI

```sh
gw check ci NUMBER --json
```

[The ci-checks skill](../ci-checks/SKILL.md) explains the snapshot. A
closed `pr.state` ends that review's run. For a merged review named in a
resumed run, recover the merge receipt through step 9's forge readback and
go straight to step 10. An unrelated past merge is outside this invocation.
For each open GitHub review named by number, run step 5's
`gw stack-link NUMBER --json` here before waiting for CI. Apply the same
refusal and merge scope rules.
A draft is the user's to mark ready: report it and go on to the next. A named review
runs [the describe-pr skill](../describe-pr/SKILL.md) here, as step 5 did
for this checkout's; a title or body it corrects is a row for the record.
Then wait for CI:

```sh
gw check ci NUMBER --wait --json
```

`passed` goes to step 8, and so does an empty `checks` list once the wait
returns: a review with no CI ships on the request to ship it. `blocked`, or
an `unknown` with checks in it, is a blocker: a manual job is for a person
to decide. `failed` is below.

### When GitHub has no runner

GitHub cancels a job that waits about 15 minutes for a runner. On a GitHub
review that is `failed`, run this before reading any log:

```sh
gw ci-retry NUMBER --json
```

`jobs` names each job that did not pass, and `noRunner` says whether a runner
ever took it. `dependent` marks a job that failed only because it needs one of
those. Act on `state`:

| state | action |
| --- | --- |
| `failed` | a job ran and did not pass: [fix it](#fixing-a-failure) |
| `running`, `waiting` | run the command below in the background, and go on with the next review meanwhile |
| `passed`, `no-runs` | read `gw check ci NUMBER --json` again |
| `gave-up` | 24 hours passed without a runner: a blocker, so tell the user |
| `merged`, `closed` | that review's run ends |

```sh
gw ci-retry NUMBER --wait --json
```

It reruns those jobs 15 minutes after the first attempt, then up to 4 hours
apart, and returns when the state is none of `running` and `waiting`. In a
host that cannot run it in the background, end the turn with a wakeup at
`next` and run the command without `--wait` then. Exit 3 means GitHub could
not be read or refused the rerun: report its message. Never rerun one of these jobs by hand: a rerun can
cancel another run in the same concurrency group, which `gw ci-retry` checks.

The session can end first. `gw ci-retry --list --json` prints what was
watched, in every repository, with the `path` of its checkout. Resume a
review there by shipping its number. The list is a cache, so read the review
again before acting on it.

### Fixing a failure

A failure is fixed on its review's branch, in this worktree. For a named
review, switch to that branch as a [named branch](#which-change) does. A
review from a fork the user cannot push to is a blocker: report it. The branch must hold exactly `pr.headSha` before anything changes. If
it is behind, `git merge --ff-only` its remote-tracking ref; if it has
diverged, stop and report it rather than choosing a side.

For each failing check, read its log as the ci-checks skill shows, and find
the cause before changing anything:

| cause | remedy |
| --- | --- |
| the code or a test is wrong | fix it, run that test and the repository's checks |
| formatting or generated files | run the repository's formatter or generator, read its diff |
| GitHub had no runner for the job | [`gw ci-retry`](#when-github-has-no-runner) |
| the runner was lost or the job timed out | `gh run rerun RUN --failed` or `glab ci retry JOB`, once |
| the base moved and the branch is out of date | `gw sync`, then steps 3 and 4 again, in the branch's worktree |

Never make a check pass by skipping, deleting or loosening it, and never
edit CI configuration to get past a failure unless the configuration is
what is broken. `gh pr update-branch` is no remedy: it merges the head
branch into this one. Commit by path as in step 2, push as in step 4, and
put every problem and its fix in the record.

After a push the old snapshot is about a commit that is no longer the head:
run describe-pr again for the new commits, then wait again. Three remedies
that fail on one cause make it a blocker: stop and report what was tried.

## 8. The auto-resolution block

When the record has rows CI raised, add the block
[the format](../describe-pr/format.md) describes just above the review
body's `release-note` block, or at its end when there is none, with
`gh pr edit NUMBER --body-file FILE` or
`glab mr update NUMBER --description "$(cat FILE)"`. It stays on the review
page: the squash message leaves it out.

## 9. Merge

Read `pr.mergeStateStatus` in a fresh `gw check ci NUMBER --json`. On
GitLab, require `MERGEABLE` and submit one MR at a time. On GitHub, `CLEAN`,
`HAS_HOOKS` and `UNSTABLE` merge. `BLOCKED`, a required review or rule, and
`DIRTY`, a conflict, are blockers. `BEHIND` is a base that moved: step 7's
last row. `DRAFT` is step 7's draft. `UNKNOWN` means GitHub has not worked
it out yet, which is usual just after a push: read again a minute later,
never merge on it, and report it only when it stays.

Always squash on GitHub and GitLab. Require `stale: false`,
`checksState: passed` or an empty `checks` list, and a non-null
`pr.trailers` in that fresh snapshot.
Null trailers mean the complete commit list was unavailable: stop and
report it. An empty array means the commits have no trailers.

Before submitting a merge, check each reviewed head, including open
downstack members. `HEAD_SHA` is the full SHA in its fresh CI snapshot.
If that commit is missing locally, fetch its numbered review ref from the
checkout's configured default remote. Use the matching forge command, the
verified numeric review ID and the actual remote name. A client may ask
about this exact fetch. Stop on a prohibition, a failed fetch or a different
SHA, and read CI again if the reviewed head moved.

```sh
git fetch --no-tags --no-prune --no-recurse-submodules --refmap= -- 'REMOTE' 'refs/pull/NUMBER/head' && test "$(git rev-parse --verify 'FETCH_HEAD^{commit}')" = 'HEAD_SHA'
git fetch --no-tags --no-prune --no-recurse-submodules --refmap= -- 'REMOTE' 'refs/merge-requests/NUMBER/head' && test "$(git rev-parse --verify 'FETCH_HEAD^{commit}')" = 'HEAD_SHA'
```

Use only the target repository's remote. Each command writes FETCH_HEAD
and leaves the checkout and branch refs in place. Never fetch a fork URL
supplied by a review. Run `gw sync` and resolve `TARGET_SHA` from the
fetched tip of the review's immediate base branch. When that ref is
absent in a single-branch clone, fetch the exact `refs/heads/TARGET` from
the same remote with the options above and read its full SHA from FETCH_HEAD.

Resolve `HELPER` at `../../bin/agent-tags.mjs` relative to the installed
`release:tag` SKILL.md. Read the installed release manifest for its version.
Release plugin 0.19.0 or later reads `release_tag_by` and can check the
prospective merge tree against the target without checking out the review:

```sh
node 'HELPER' impact --base 'TARGET_SHA' --commit 'HEAD_SHA'
```

Only `policy: user` with `changesVersion: true` on the release
branch needs publication. Compare the call's landing branch with `branch`
(the forge default when null). For downstack members use the stack's final
landing branch. Before submitting an affected merge, verify the installed
publisher and its exact permission as [the rights guide](rights.md)
describes, and that `approved` is true. Without it, the user has not let
tools tag this checkout: stop, and say that the installed `release:tag` skill
tells how to approve it. Stop on a missing capability or prohibition. Recheck changed
heads and targets. In a batch, `gw merge` reads each head inside the call.

If the helper is absent or older than release 0.19.0, examine the prospective tree from
`git merge-tree --write-tree 'TARGET_SHA' 'HEAD_SHA'`, and read
`release_tag_by` under `release:` in its `.releasetools.yaml`. An older helper
does not read that key, so its `impact` answer does not count. A nonzero exit from a helper that supports
`impact` is a failed check and blocks submission. An absent
`.releasetools.yaml`, an unset `release_tag_by`, `github` or `ci`, or a
clearly different release branch permits ordinary shipping. A declaration
that sets `release.tagging`, a root `.toolfile` with a `[releasetools]` table,
or a `release_tag_by` other than `user`, `github` or `ci`, is an invalid policy. For a `user` review onto its release
branch, unchanged blobs for the declaration and every
declared manifest between target and prospective tree also prove no release. Check exact
paths in Git, including absent manifests. A changed version file or an
ambiguous declaration needs the impact command of release 0.19.0 or later. A conflict,
invalid policy, failed impact check or uncertain release impact blocks
submission. A held review stops at the prepared merge command.

For GitHub, `gw merge` builds the squash message: the title followed by
` (#NUMBER)`, then the review body without its `Generated with` footer and
auto-resolution block, keeping any `release-note` block, then each of
`pr.trailers` the body lacks. When the body holds another part that only
makes sense on a review page, such as a `## Review guide` section,
screenshots or task lists, write the body without that part and with the
trailers to a file with the Write tool, and add `--body-file FILE`.

GitLab uses the same rules and the `(!NUMBER)` suffix. Unless held,
mark each named ready review with `gw q label NUMBER --shipit --json`
just before submission. Stop on a label failure. This label alone never
enrolls a review. For both forges, `gw merge` checks the labels again on
every review it would merge. It comments on a `worktrees:donotmerge`
veto and refuses. Respect every hold and never retry through the forge.

Merge one review:

```sh
gw merge NUMBER --match-head-commit HEAD_SHA --json
```

For several GitHub reviews, or the reviews of a native stack, make one call
that names every ready review in order, bottom first:

```sh
gw merge NUMBER_1 NUMBER_2 NUMBER_3 --json
```

It takes no `--subject`, `--body-file` or `--match-head-commit`: `gw merge`
reads each head and its CI, and builds each message. A native stack takes one merge call
on its highest member named, which merges every open member below it; GitHub
builds those members' messages from the repository's squash settings, and
`gw merge` warns when those are not the title and body. One call on the top
of a native stack, with one number, does the same for the stack below it.

Run `gw merge` in the background where the host can, as for
`gw check ci --wait`, and collect its stdout, stderr and exit status when
it finishes. Otherwise set the host tool's timeout above 11 minutes for
each merge call it makes, for example 15 minutes for one: each call can wait
ten minutes for the stack and one minute for the merge operation, with forge
reads extending those windows.
A host timeout leaves the merge outcome uncertain; read the PR before any
further attempt, as below.

`HEAD_SHA` is the `pr.headSha` CI passed on. A changed head needs fresh CI
before another merge attempt. Never add
`--admin`, `--auto` or `--delete-branch`.

For GitHub, both Codex and Claude call `gw merge`. It checks each head SHA
and fresh CI, the open stack members below a review included, and waits up
to ten minutes for a stack to settle from a merge below it. It uses
GitHub's asynchronous merge API with the repository's default queue
behavior. The subject and body reach direct merges; a merge queue controls
its own commit message and strategy. After a stack merge it moves each
local branch above the merge to GitHub's rewritten copy where nothing would
be lost, and names the worktree where `gw fast-forward` must run for one
checked out.

Read stdout, stderr and the exit status. With one number, JSON carries
`status`, `pr`, `sha`, `uuid`, `message`, `merged`, `remaining`, `branches`
and `warnings`, along with `head` and `lastSync`. With several, it carries
the last call's `status`, one such object a call in `results`, and
`merged` and `remaining` for the whole run. `merged` lists every review that
merged, with its merge commit; `remaining` lists every review still open,
with its head, base, merge state and checks. Report both.

| status | action |
| --- | --- |
| `merged` | Report `sha` as the merge commit and continue to the next review. |
| `enqueued` | Report queued and leave dependent reviews waiting. |
| `pending` | Report the request UUID and that the merge may still complete. Leave dependent reviews waiting. |
| `failed` | Report `message` and leave dependent reviews waiting. |
| `head-moved` | Repeat CI for `sha` as below; retry once for this PR. |
| `refused` | Several numbers only: report `message`, and leave this review and the ones after it waiting. |

Exit 0 covers `merged` and `enqueued`; it alone does not prove a merge.
Exit 1 covers `pending` and `failed`. Exit 4 is `head-moved`: nothing was
submitted. A refusal exits 3 with stderr, and with JSON only when several
numbers were named. With several, the exit status is the last call's. An unknown command or
invalid arguments exits 2. Report refusals as written. Do not retry through `gh pr merge` or `gh api`.
The one refusal with a remedy names a base left on a merged branch: run
step 3 in the branch's worktree, as [which change](#which-change) says,
push through step 4, then return to step 7 for this PR and make one `gw merge` call for it and
the reviews after it.

On the first `head-moved` for this PR, record that its one retry is in use.
`NEW_SHA` is the result's `sha`. Return to step 7 for this PR and run:

```sh
gw check ci NUMBER --wait --json
```

Require `pr.headSha` to equal `NEW_SHA`, `checksState` to be `passed` or
`checks` to be empty, `stale` to be false and `pr.trailers` to be non-null. A different head is
another movement: stop and report it. Repeat steps 8 and 9 using that
completed wait as step 9's fresh snapshot, including its merge-state check.
Then call `gw merge` with `NEW_SHA`, rebuilding any body file from that
snapshot's `pr.trailers`; with several numbers, make one call naming this review and
the ones after it, and `gw merge` reads the new head itself. A second
`head-moved` for this PR is a stop: report its new SHA and leave dependent
reviews waiting.

Save each merge result in the run's record before retrying a head or moving
to another review. For GitHub, read the top-level receipts even if the final
call refused, failed or queued. With the captured JSON in `RESULT`:

```sh
cat RESULT | jq -c '.merged'
```

Save each review number, full merge SHA and target `pr.repository` from its
fresh CI snapshot. This field includes the forge host. Set `REPOSITORY_URL`
to `https://` followed by that field. A row without a full SHA needs
forge readback. Use the matching command below after every GitLab merge,
after a pending or uncertain submission, and for every review whose
publication this run resumes. Set `REPOSITORY` to the recorded target
project and use the recorded review number. Refuse a different repository
on resume.

```sh
gh pr view NUMBER --repo 'REPOSITORY' --json state,mergeCommit | jq -r 'select(.state == "MERGED") | .mergeCommit.oid | strings | select(test("^[0-9a-f]{40}\\z"))'
glab mr view NUMBER --repo 'REPOSITORY' --output json | jq -r 'select(.state == "merged") | (.merge_commit_sha // .squash_commit_sha) | strings | select(test("^[0-9a-f]{40}\\z"))'
```

Require a successful forge read and an exact landed commit. On resume it
must agree with any SHA already recorded for that review. Keep an open,
queued or uncertain review waiting. Never substitute the source branch's
SHA or resubmit a merge on an uncertain answer. Collect every other
confirmed receipt even if this review still has none.

With `--hold-merge`, do not merge. Print the one command that merges:
`gw merge NUMBER --match-head-commit HEAD_SHA --json` for a single review,
or `gw merge NUMBER_1 NUMBER_2 --json` for several GitHub reviews. When the merge needs a
message file, make one that outlives this session with
`mktemp -t ship-it.XXXXXX`, write it as above with the Write tool, and print
its contents too.
Print the command with every value written out, any file's path included.
A changed head requires fresh CI. In Claude Code,
`!` before the command runs it in the session. The user may run it, change
it, or merge another way.

## 10. Afterwards and the outcome

Once the run has merged at least one review, bring the checkout that holds
the head branch up to what landed, usually the main checkout:

```sh
gw list --json | jq -c '(.head.ref // "" | sub("^refs/remotes/[^/]+/|^refs/heads/"; "")) as $b
  | {branch: $b, path: [.worktrees[] | select($b != "" and .branch == $b) | .path][0]}'
```

A null `path` means no checkout holds it, and nothing needs moving. Else
follow [the fast-forward skill](../fast-forward/SKILL.md) in that
checkout, with `(cd 'PATH' && gw sync && gw fast-forward --json)`. On the head
branch it only fast-forwards. If the branch is ahead of the remote, report the
refusal and leave the branch where it is.

Then delete the local branches this run merged and no other: the
`pr.headRef` of each review with a full merge SHA in the record. When this
worktree stands on one of them, leave it first. In the main checkout, switch
to the head branch as [which change](#which-change) says. In any other:

```sh
git switch --no-guess --detach 'refs/remotes/REMOTE/HEAD_BRANCH'
```

Uncommitted files come along. When git refuses because one would be
overwritten, stay on the branch and leave it out of the next command:

```sh
gw branch prune 'BRANCH_1' 'BRANCH_2' --yes --json
```

It deletes a branch only when its commits are proved merged, and prints the
command that restores it. Exit 3 means it kept at least one, such as a branch
checked out in another worktree: name each kept branch and its `why` in the
outcome, and leave it. `no local branch` is nothing to do. Never add
`--delete`, and never delete one another way. No bundled permission rule
covers this command, so the client may ask; when it is refused, report the
branches left.

The worktree stays, for reuse: `gw branch create NAME` starts the next piece
of work in it. Remove a worktree only when the user asks.

When step 1 started the branch on a head branch that held commits of its
own, and step 4 pushed it, put the head branch back where its remote is,
whatever the outcome, since those commits are on the pushed branch now. Do
it only while no checkout holds the head branch, which the lookup above
shows as a null `path`:

```sh
gw sync
git rev-parse 'refs/remotes/REMOTE/HEAD_BRANCH'
git update-ref 'refs/heads/HEAD_BRANCH' 'NEW' 'COMMIT'
```

`COMMIT` is the commit step 1 noted and `NEW` the one `git rev-parse`
printed, both in full. git refuses when the head branch is no longer at
`COMMIT`, and the client may ask first. Report both, and the command that
puts the head branch back: `git update-ref 'refs/heads/HEAD_BRANCH'
'COMMIT' 'NEW'`, or `git reset --keep 'COMMIT'` from a checkout on the head
branch. A checkout that holds the head branch, or a run that stopped before
the push, leaves the head branch where it was: say so.

After synchronization, check the actual landed tree for each confirmed receipt,
including on resume. Apply step 9's version check with the merge commit as
`HEAD_SHA` and its first parent as `TARGET_SHA`. Run `impact` when supported.
If the helper is absent or the installed version lacks the command, use step
9's read-only proof on the landed tree. A supported command that fails leaves
the receipt confirmed and publication blocked. If no checkout holds the head
branch, run `gw sync`
from the shipping checkout first. On a sync or evidence failure preserve the
receipts and report the blocker. For a batch of `user` receipts on the
release branch, publication needs at least one version change. Check the
publisher permission before publishing, including on resume. Unchanged versions
need no permission or tag write. Under `--hold-merge`, skip publication.

Invoke the installed `release:tag` with `publish` and one `--commit` per
confirmed `user` SHA on that release branch, in merge order, including
completed members of a partial batch. The helper drops unchanged versions. It runs the following command with those exact SHAs, or `node 'HELPER' publish` with the same arguments before release plugin 0.21.0:

```sh
release-tag publish --commit 'MERGE_SHA_1' --commit 'MERGE_SHA_2' --repository 'REPOSITORY_URL'
```

Group receipts by target repository. Pass the recorded target URL as `--repository`. For one receipt pass one commit pair. With none, finish the review outcomes.
The helper computes the signed tags. Never supply tag names, an audit range
or an edited plan. An unset `release_tag_by`, `github` and `ci` end at
merge without a tag write or workflow dispatch.

Report publication separately when there are tag rows or a publication
error. Preserve each tag's remote state and workflow result. A published
tag with an unconfirmed workflow still needs verification. A nonzero exit
can carry per-tag JSON or only stderr. Keep the confirmed review numbers
and SHAs in the outcome on every failure. Retry publication for those
receipts through forge readback, never through a second merge.

Lead with each review's outcome, merged with its commit, queued, pending, still
open, waiting on the one below it, held with the merge command, or blocked
with the reason, and its URL. Then the record, one short row per problem:

| review | problem | solution |
| --- | --- | --- |
| #41 | body named a flag the diff removed | dropped the line |
| #41 | `lint` failed: unused import in `ci.py` | removed it, pushed `3f2a9c1` |
| #42 | `tests` timed out on the runner | reran the job; passed |
| #42 | base still on #41's merged branch | `gw fast-forward` moved it to `main`, pushed `8c1d2ab` |

No problems is a line saying so. A blocker names the branch, worktree or
commit that holds the unfinished work. Then the head branch put back and
the command that restores it, anything left out of the commits, the missing
rights from step 0, and a release note that was not written.
