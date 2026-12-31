# Merge open GitHub pull requests

`gw merge-ready` can link stacks, rerun jobs and squash pull requests in the
default remote's repository. Each invocation needs numbers or an explicit
`--all`. Run one worker per repository.

| Command | Scope |
| --- | --- |
| `gw merge-ready 41 42 --wait --json` | Check the named reviews and wait for CI |
| `gw merge-ready --all --wait --json` | Read all pages of open PRs once and wait on those numbers |
| `gw merge-ready --all --json` | Run one pass, suitable for a scheduler |
| `gw merge-ready --all --watch 300 --json` | Discover open PRs each pass, sleeping five minutes between passes |

`--wait` checks waiting reviews every 30 seconds for up to 30 minutes.
It gives new checks two minutes to appear. `--watch SECONDS` needs
`--all` and a positive interval. It continues through empty passes until
interrupted, a repair is needed or a merge fails or has an uncertain outcome.
Both modes finish the current pass before handing back a failure.

## Merge rules

The worker reads live CI and GitHub's merge queue. It skips drafts,
queued PRs and PRs with auto-merge enabled. It links dependent PRs with
[`gw stack-link`](stack-link.md) and waits for their parents to merge.
Naming a child can link its stack but never authorizes a parent merge.
Only the lowest eligible PR targeting the default branch can merge.
The worker checks the rewritten child on a later pass.

Checks must pass with at least one success. Missing reviews, requested
changes, conflicts and unreadable checks block the merge. The worker
uses [`gw merge`](merge.md) to recheck the head, stack and CI, preserve
commit trailers and submit a squash pinned to the checked SHA. GitHub
enforces branch rules. Other PRs can proceed when one is blocked.

For red CI, [`gw ci-retry`](ci-retry.md) supplies the runner checks, retry
intervals and 24-hour limit. The worker never edits code or calls a model.
The [queued skill](../../plugin/skills/queued/SKILL.md) handles repairs and
returns the new commit to the worker.

For unattended processing limited to marked reviews in allowed repositories,
use [gw q merge](q.md). `merge-ready` takes its scope from the arguments.

## Reports and exit codes

`--json` prints one line per watch pass or one final line for a single run
or `--wait`. Each report names the `repository` and lists `results` by
`number`. Read all rows, including on failure.

| Status | Meaning |
| --- | --- |
| `merged` | Check `sha` for the merge commit. A PR already merged before the read has no receipt here. |
| `enqueued` | GitHub has the review in its merge queue. |
| `waiting`, `head-moved` | Check again after CI, a retry, a parent merge or a head change. |
| `draft`, `closed`, `blocked` | The worker skipped this review. A blocked row gives the reason. |
| `repair` | Inspect the failing `checks` and `jobs` at `headSha`. Verify the head before editing. |
| `pending`, `refused`, `failed` | Check the merge outcome on GitHub before resubmitting. |

Exit 0 means the pass completed. Reviews can still be open. Exit 1 means
a repair needs attention. Exit 2 reports invalid arguments. Exit 3 takes
precedence over repairs for an uncertain or failed merge, an unavailable
repository or offline mode. A scheduled job should pause on exit 3.
Resume a one-time request with only the unfinished numbers from its report.
