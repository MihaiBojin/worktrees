# Unreleased

## worktrees-push-setting-retired-1

`gw push` no longer reads `worktrees.pushHead` from Git config. It publishes the head branch only where
`.releasetools.yaml` on the remote head branch lists `merge-by-pull-request` under `conventions.except`. With
`worktrees.pushHead` set to `true` and no such line, `gw push` on the head branch is refused at exit 3. With it set to
`false` and that line present, the push now goes through.

### Where

The Git config of each clone that set `worktrees.pushHead`, and `.releasetools.yaml` at the root of that repository.
Everybody who works in the repository reads the second.

### Detect

In the clone, this prints the value when the clone is affected, and nothing otherwise:

```sh
git config --get worktrees.pushHead
```

### Ask first

Whether everybody with push access may publish the head branch without a pull request. The exception holds for every
clone, where the old setting held for one. A clone with a release older than this one still needs
`worktrees.pushHead`, so unset it only after `gw` is updated there.

### Change

If the answer is yes, add the exception to `.releasetools.yaml` on the head branch, keeping the names already listed,
and publish it through a pull request or with `git push`:

```yaml
conventions:
  except: [merge-by-pull-request]
```

Then, whatever the answer, remove the setting from the clone. Use `--global` in place of `--local` when it was set there:

```sh
git config --local --unset-all worktrees.pushHead
```

### Verify

`git config --get worktrees.pushHead` prints nothing. If direct pushes stay allowed, this lists `merge-by-pull-request`,
with the remote and the head branch in place of `origin/main`:

```sh
git fetch origin && git show origin/main:.releasetools.yaml
```
