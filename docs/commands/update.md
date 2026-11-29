# worktrees update

`gw update` merges the fetched review target into the checked-out branch.
It requires a clean checkout and retains the branch's existing commits.
It refuses a merge that would overwrite an ignored file, including a path
that differs only by case on a case-insensitive filesystem.
The head branch uses `gw fast-forward`.

```console
gw update --json
gw update --continue --json
gw update --abort --json
```

An open review uses the fetched tip of its target, including a release
branch without a review of its own. A branch
without a review uses the remote head branch. A finished parent can be
retargeted when its fetched tip and merge commit are ancestors of the
head branch. A squash or rewritten remote branch can require dropping
commits, in which case the command refuses.

Exit 1 reports conflicts in `paths`. Stage the resolved files by path and
use `--continue` to commit with the configured signing settings.
If signing fails, repair the signer and run `--continue` to retry.
`--abort` restores the checkout where the update started. Both require
the merge that this command started in this worktree.

JSON includes `operation` (`merge`), `result`, `branch`, `paths` and the
full commit IDs `previous`, `target` and `sha`. Exit 0 reports a completed
operation. A refusal exits 3.
