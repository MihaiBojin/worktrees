# CI retry

`gw ci-retry NUMBER` reruns the GitHub Actions jobs of a pull request that no
runner picked up. GitHub cancels a job that waits about 15 minutes for a
hosted runner. No step of the job ran, so a rerun is the remedy.

```console
gw ci-retry 42                                       # one look, and a rerun if due
gw ci-retry 42 --wait --json                         # until somebody is needed
gw ci-retry --commit SHA --workflow tests.yml --wait # one workflow on a commit
gw ci-retry --list                                   # what is being watched
```

A job counts as one without a runner when it has no runner and no steps, and
its annotation says the job `was not acquired by Runner`. Every other failure
is returned and never rerun: a failing test, a timeout, a cancelled run.

A job that `needs` the lost one, such as a summary job, fails with it and is
rerun with it. GitHub creates such a job only when the jobs it needs have
ended, so `dependent` is true for a failed job created after the lost one
ended.

## When it reruns

The first rerun comes 15 minutes after the first attempt ended. The next ones
wait 30 minutes, 1 hour, 2 hours, then 4 hours each. After 24 hours without a
runner the state is `gave-up`. A new push starts the count again.

A rerun waits while another run of the same workflow is unfinished on the
same branch, because GitHub could cancel that run where the two share a
concurrency group.

## The answer

| state | meaning |
| --- | --- |
| `passed` | every run finished and passed |
| `failed` | a job ran and did not pass |
| `running` | a run is unfinished, or was just rerun |
| `waiting` | a rerun is due at `next` |
| `gave-up` | 24 hours passed without a runner |
| `no-runs` | no run started within 2 minutes |
| `merged`, `closed` | the pull request is no longer open |

`--json` has `repository`, `number`, `workflow`, `sha`, `state`, `jobs`,
`reran`, `since` and `next`. Each of `jobs` has `name`, `conclusion`,
`noRunner`, `dependent` and `link`. `passed` covers GitHub Actions only: read
`gw ci-checks` before a merge.

`--wait` returns when the state is neither `running` nor `waiting`, which can
take 24 hours. It gives up after ten reads in a row fail.

## The list

Each look writes the pull request or commit to
`${XDG_STATE_HOME:-~/.local/state}/worktrees/ci-retry.json`, with its state,
its checkout and when to look next. `gw ci-retry --list` prints it, so an
agent that starts later knows what to look at. It is a cache: the command
reads GitHub again before it acts. A closed pull request leaves the list when
it is next read, and any entry leaves after 7 days without a read.

Exit 0 means the forge was read, whatever the state. Exit 2 is a usage error.
Exit 3 means nothing was read or rerun: `WORKTREES_OFFLINE` is set, the remote
is not on GitHub, or GitHub refused.
