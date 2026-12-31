# Queue GitHub pull requests and GitLab merge requests

Run one worker on a machine with authenticated `gh` or `glab`. The queue
starts empty. Allow each target on that machine. Use the same forge account
to apply `worktrees:queued` from any checkout or the forge UI.

```console
gw q repos allow github.com/owner/repo
gw q repos allow gitlab.com/group/subgroup/repo
gw q repos list
gw q scope
gw q repos disallow gitlab.com/group/subgroup/repo
```

The worker saves the host, path, numeric project ID and account ID in
`$XDG_STATE_HOME/worktrees/queue.json` (default
`~/.local/state/worktrees/queue.json`). It checks those IDs and the latest
queue label event before acting. A renamed or replaced project or a different
account needs fresh authorization. Allow only repositories whose queued
reviews can land without a separate release or signing step.

`gw q scope` shows open reviews in allowed repositories. Add `--json` for
heads, bases, queue labels and reasons. `gw q scope --mine` lists your own
open reviews across authenticated public hosts and hosts on the list.
Repeat `--host HOST` to choose hosts. When GitHub withholds some results,
gw prints the visible reviews and reports an error for the incomplete list.
Discovery changes nothing, including
for contributions to external projects.

## Register reviews

In the target repository's checkout, supply one or more review numbers or
`-a` or `--all` for all currently open reviews. Each command adds the selected
labels and verifies them. Remove a label on the forge to lift its hold.

```console
gw q label 42 --queued
gw q label 42 43 --donotqueue
gw q label --all --queued
gw q label 44 --donotmerge
```

| Label | Effect |
| --- | --- |
| `worktrees:queued` | Allow the worker to process this review in an allowed repository. |
| `worktrees:donotqueue` | Exclude it even if queued. A direct ship remains possible. |
| `worktrees:donotmerge` | Block merging through gw. A human can still merge on the forge. |
| `worktrees:shipit` | Record that ship-it marked the review ready. This alone grants no queue access. |
| `worktrees:askahuman` | Hold the review for human judgment. |

`ship-it --queued` adds `--queued --shipit` after publication and returns
**queued, pickup unconfirmed**. If the worker is offline the labels stay.
On pickup, gw comments once per accepted head SHA. A pickup confirms that
a worker saw this commit. Only a merge receipt confirms that it landed.

## Process the queue

```console
gw q run --json
gw q run --repo github.com/owner/repo --every 5m --json
```

Without a filter, each pass scans all allowed repositories. `--repo`
narrows that scope to one allowed target. The worker needs no checkout for
discovery or merge. A local lock excludes overlapping workers on the same
state directory. Run only one machine against the queue.

The worker processes independent reviews by creation time. It follows
base branches, links eligible GitHub stacks and waits for each parent to
land before checking the child again. Only a review targeting the default
branch can land. A blocked parent holds its descendants. Check a child
whose base still names a finished branch before retargeting it. On GitLab,
`rebase` with `retarget: true` means the target branch still points to the
head of a merged parent.

The worker requires passing CI. [CI retry](ci-retry.md) retries GitHub
jobs that got no runner. [Merge](merge.md) reads live labels before
submission and pins the head SHA. A merge veto gets one abort comment per
head. Labels cannot cancel a merge the forge has already accepted.

`--json` prints a `results` array in one object per pass. A pass finishes
other eligible reviews before returning for help.

| Exit | Result |
| --- | --- |
| 0 | The pass finished. Check each status, including waiting, blocked and enqueued reviews. |
| 1 | A `repair`, `conflict` or `rebase` needs attention. |
| 2 | Invalid arguments. |
| 3 | A worker error or failed, refused or uncertain submission. Verify the forge outcome before retrying. |

Run `gwqrun` in fish or zsh for one pass. `gwqrun --every 5m` starts
immediately and waits five minutes after each successful pass. Use a
positive whole number with `s`, `m` or `h`, such as `30s`, `5m` or `1h`.
The worker exits on errors or repairs. Press Ctrl-C to stop it sooner.
Existing `gw q merge --watch 300` commands still work.

Run `gwh` for the [queue shortcuts](../../README.md#queue-shortcuts) and
the other commands the plugins provide.

The CLI never calls a model or edits a checkout. The
[queued skill](../../plugin/skills/queued/SKILL.md) handles repairs in
trusted checkouts, returns fixed heads for fresh checks and flags possible
behavior changes with `worktrees:askahuman`.

| Client | Session watch | Scheduled single passes |
| --- | --- | --- |
| Claude Code | `/worktrees:queued loop 5m` | `/worktrees:queued schedule 5m` |
| Codex | `$worktrees:queued loop 5m` | `$worktrees:queued schedule 5m` |

A schedule needs the client's scheduler and its permissions. Each tick
runs a single pass. Supply a repository and deadline to limit the run.
