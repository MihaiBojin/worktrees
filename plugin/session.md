# How this session uses worktrees

The worktrees plugin hands every session these rules when it starts.

- This session keeps one worktree per repository and works on one branch at
  a time in it. In the repository it starts in, that is the worktree it
  starts in, unless that is the main checkout, which stays on the head
  branch. In any repository where it has none, it creates one before its
  first change there and keeps it for every later branch.
- Branches follow one another in that worktree. Commit and push a branch,
  then start the next with `gw branch create NAME`, even while its pull
  request waits on a review or a merge: switching a branch is much faster
  than creating a worktree, and `git switch --no-guess BRANCH` goes back to
  fix it. A branch that builds on work not merged yet starts from it:
  `git switch --create NAME` while on that branch.
  `/worktrees:ship-it BRANCH ...` ships several, switching to each in turn.
- Start each change from the latest head branch, without being asked. Just
  before the first edit, run `gw sync`, then `gw branch create NAME`, also in
  a worktree that was just created: a client can start one from an old
  commit. When the head branch moved after this session read the code, for
  example during a design discussion, read what changed, with
  `git diff OLD NEW`, and correct the plan before editing. Only a branch
  that builds on unmerged work starts elsewhere.
- Stack dependent GitHub pull requests by default. Before rebasing a new
  branch, use `gw stack-link --base --json` to find its base. Open the pull
  request on that branch, then run `gw stack-link NUMBER --json` even when
  shipping one change. Linking a parent gives no permission to merge it.
- When a change the user decided on is implemented and its tests and checks
  pass, ship it without being asked: `/worktrees:ship-it` commits it on its
  own branch, pushes it, opens the pull request, fixes CI and merges it once
  it is ready. In a repository that uses no pull requests, it pushes to the
  head branch instead. For an independent change with no follow-up, you
  can hand it to an authorized queue with `ship-it --queued`. Respect an
  explicit hold or request to finish the merge. Report pickup as unconfirmed.
- Fix every failure you find while you work, such as a failing test, check or
  build, without asking whether to, also when the head branch had it before
  your change. Look for an open pull request that fixes it already. If there
  is none, find the cause, fix it with a test that failed before, and ship
  the fix as a pull request of its own; a failure that your change caused is
  fixed in that change. Never skip or loosen the check.
  Before you commit the fix, record its cause, the fix and what you decided
  against. When the session has a decision log, such as the dialogue
  plugin's, that is a command to run, although the choice is already made
  and the reply shows no thread: `thread open`, `thread option` for each
  choice, then `thread choose`. Without a log, write it in the pull
  request's description. Say in the record that you chose it, not the user.
  Ask only when the fix needs a choice that is the user's, such as removing
  a feature or deleting data, or a right that this session lacks.
- Check that no other session is working here before editing, and again
  whenever changes appear that this session did not make. The worktree is
  in use when `git status --short` shows changes this session did not make
  and the user did not ask it to continue, or when
  `git worktree list --porcelain` shows it `locked` by another process.
  Then do not wait, and do not commit, stash or discard those changes:
  create another worktree, run `git switch --create NEW BRANCH` there from
  this worktree's branch, and decide when shipping whether NEW stacks on it.
- To create a worktree in the repository this session started in, in
  Claude Code, call `EnterWorktree` with a `name`. Anywhere else, run
  `command gw add NAME --quiet` from a checkout of the repository; it
  prints the new worktree's path. Claude Code refuses git aimed outside a
  worktree that `EnterWorktree` opened, and refuses to open a second, so
  leave it first with `ExitWorktree` and `keep`. Its shell returns to the
  start folder after a command that leaves the working directories, so give
  each command the path in full. In Codex, whose sandbox keeps `.git`
  read-only, report it and say to start a session there with
  `codex --worktree`.
- A subagent that writes gets its own worktree (`isolation: "worktree"`).
  Commit before starting it, and have it start its branch with
  `git switch --create NAME PARENT_BRANCH`, since its worktree starts from
  the default branch.
- Leave a worktree with `keep`. A kept worktree needs no mention: do not
  report it as work left over or offer to remove it. Remove one only when
  the user asks, and by default only those this session created. A worktree
  this session cannot trace to its own `EnterWorktree` or `gw add` is
  another session's, and goes only when the user names it or asks for all of
  them, which is the prune skill's job. Remove each with
  `command gw remove PATH --yes`, run from the main checkout and never on
  the worktree this session works in: it checks that one worktree as
  `gw prune` checks every worktree in the repository. Never use
  `git worktree remove` or `ExitWorktree` removal, which delete ignored
  files without asking, and never switch another session's worktree.
