# Unreleased

## worktrees-plugin-merge-renamed-2

The `queued` skill replaces the `merge` skill in Claude Code and Codex.
The CLI still accepts `gw merge` and `gw merge-ready`.

### Where

Check saved agent prompts, schedules and repository instructions.
Other contributors may use the same instructions and schedules.

### Detect

Search each prompt or instruction file for the old invocation.

```sh
grep -nE '[$/]worktrees:merge([^[:alnum:]_-]|$)' FILE
```

Check the same text in the client's scheduled tasks.

### Ask first

Confirm that every reader of shared instructions has the plugin and
CLI from this release or later. Confirm which repositories the worker
may merge and which reviews it should process before changing a schedule.

### Change

Replace `$worktrees:merge` with `$worktrees:queued` in Codex and
`/worktrees:merge` with `/worktrees:queued` in Claude Code. Keep one-time
requests scoped to the same reviews.

For a scheduled queue, use `once` on each tick with the approved repository.
Allow the target with `gw q repos allow HOST/OWNER/REPO` on one worker.
Apply `worktrees:queued` only to approved reviews. To keep an explicit
schedule that covers every open GitHub pull request in one repository,
run `gw merge-ready --all --json` in that checkout on each tick.

### Verify

The search finds no old invocations in the updated prompts, instructions
or schedules. Check that the client lists the queued skill. For a queue,
run `gw q scope --json` and verify the target and enrolled reviews before
enabling the schedule.
