# worktrees push

`gw push` sends the branch you stand on to the default remote, and the
shell plugin's `gwpu` runs it. `gw push --tag NAME` publishes one existing
local tag to that remote. Both forms require network access.

```console
gw push
gw push --json
gw push --to review/fix-parser
gw push --replace
gw push --tag release/v1.2.3 --json
```

By default, the remote branch has the local branch's name. Use `--to NAME`
to choose a different remote branch for this push only. Give a branch name
such as `review/fix-parser` without a remote or `refs/heads/` prefix.
A different destination leaves upstream tracking unchanged. Repeat `--to`
on subsequent pushes. It works with `--ff-only` or `--replace` and cannot
be combined with `--tag`. The lease, remote work checks and head branch
policy apply to the destination.

A branch push fetches the default remote first, whatever `WORKTREES_SYNC_TTL` says,
since both checks below judge the remote copy as it is now. A failed fetch
is a refusal. A new same-name branch is pushed with
`git push --no-follow-tags --set-upstream REMOTE BRANCH`. An existing feature branch is pushed with
`--force-with-lease=refs/heads/BRANCH:SHA`, where `SHA` is the commit the
fetch read, so a push that lands after the remote moved again is refused by
git. A branch the remote already holds at the same commit pushes nothing.

`gw push --ff-only` requires the fetched remote tip to be an ancestor of
the local branch. It applies both checks below and sends an ordinary push.
Git rejects an incompatible remote change that arrives after the fetch.
The parser permits only one of `--ff-only`, `--replace` and `--tag NAME`.

## Publish the head branch

`gw push` publishes the head branch, `main` or a custom default branch, in a
repository that takes changes without a pull request. The repository says so
by excepting the
[merge-by-pull-request](https://github.com/releasetools/conventions/blob/main/conventions/merge-by-pull-request.md)
convention in `.releasetools.yaml` at its root:

```yaml
conventions:
  except: [merge-by-pull-request]
```

The file is read from the remote head branch's commit, as the fetch just
found it. A copy in the working tree or in a commit not pushed yet permits
nothing, so the exception itself first lands through a pull request or
`git push`. It holds for every clone. The forge's branch protection still
applies.

The push is a normal fast-forward push.
It fetches first and refuses rewritten history, even with `--replace`.
Concurrent remote updates remain subject to Git's fast-forward check.
Feature branches keep the checks below and their leased pushes.

## Two checks

The remote copy may hold commits the branch lacks. Each commit the copy has
and neither the branch nor the head ref holds is compared by patch-id with
the branch's commits and the head ref's. One that matches neither, is not
part of a change the head ref already merged, and was not made in this
clone is work the push would delete: another clone's commit, or GitHub's
rewrite of a stacked branch holding something the branch never had. The
run refuses and lists them:

```console
✗ origin/fix-parser holds 1 commit fix-parser lacks, so pushing it would delete them:
    3f2a9c1 Handle empty input
  gw fast-forward takes a copy GitHub rewrote, or says what differs; gw push --replace pushes over them once each one is checked
```

Merge commits, including GitHub's "Update branch", and empty commits have
no patch-id in this comparison. They still count as remote work unless
the branch or the head already holds them, the merged-part proof covers
them, or the branch's reflog proves this clone made them. A merge can hold
conflict resolutions that none of its parents contains.

`git push --force-with-lease --force-if-includes` lets that push through
when the remote tip is in the branch's reflog: a branch that pulled the
commit and then dropped it in a rebase deletes it from the remote.

A commit was made in this clone when an entry in the branch's reflog that
a commit, an amend, a cherry-pick, a revert, `git am` or a rebase wrote
brought it, and the entry before did not. An amend, or a conflict resolved
during a rebase, changes a commit's patch-id; when the commit was made here,
the rewrite is this clone's own and the push goes ahead. A commit that came
by a pull or a merge was made elsewhere.

What an entry built on was made elsewhere too. A rebase entry,
`rebase (finish): refs/heads/BRANCH onto SHA`, brings only the commits
after `SHA`: `git rebase origin/BRANCH` puts another clone's commits under
the branch's own, and they stay that clone's. A `commit (merge)` entry, a
merge whose conflicts were resolved and committed here, brings the merge
commit alone, not what its other parents reach. So a branch that took
another clone's commit by either route and then dropped it, with
`git reset --hard`, `git rebase --onto` or an interactive rebase, is
refused, and `--replace` pushes over it once that commit is checked.

`--replace` lifts this check, for a person or an agent that has checked each
commit listed:
a commit another clone made, pulled here and then edited, reads as one the
branch lacks.

The branch may still carry commits the head branch already merged, by the
proofs [branch status](branch-status.md) uses: ancestry, a squash's tree or
combined patch, or matching content. A stacked branch rebased by hand after
its parent squash-merged keeps the parent's commits, and pushing it puts
them back in its pull request, or undoes GitHub's rewrite of the branch.
The run refuses and names `gw fast-forward`, which drops them. `--replace`
does not lift this check.

A rebase onto the head branch that drops nothing passes both:

```console
$ git rebase origin/main
$ git commit -m 'Cover the empty case'
$ gw push
pushed fix-parser to origin at 8c1d2ab
```

The commits on the remote copy match the rebased ones by patch-id, and none
of them is merged.

## Refusals

A branch push refuses the head branch unless the remote head branch excepts
`merge-by-pull-request`, and when it cannot read how that list is written.
It also refuses a detached HEAD, a repository with no default remote and a
head ref that does not resolve after the fetch.
`WORKTREES_OFFLINE` refuses it too, as it does `gw sync`.

## JSON

A branch push with `--json` prints an object with `head`, `lastSync` and these fields:

| field | holds |
| --- | --- |
| `branch` | the local branch pushed or refused |
| `destination` | the remote branch name |
| `remote` | the default remote |
| `pushed` | the commit the remote copy is at now; empty when nothing was pushed |
| `previous` | the commit the remote copy was at before; empty when the remote lacked the branch |
| `refused` | `remote-only`, `merged` or `non-fast-forward` for a failed check, git's reason for a push it rejected, empty otherwise |

Exit 0 means the remote holds the branch's tip. Exit 3 is a refusal: one of
the checks, with the JSON above and the reason on stderr, or a setup or
configuration refusal with nothing on stdout. Exit 1 is a push git rejected,
with the JSON above. `-q` keeps the JSON and every failure and drops the
summary line and the progress.


## Publish one tag

```console
gw push --tag release/v1.2.3 --json
```

`--tag` requires Git 2.46 or newer. `NAME` is an exact local tag name,
including any prefix. The tag must exist
before the command runs. Publication works from the head branch or a detached
HEAD and does not require a clean working tree. The command captures the raw
object ID, preserving an annotated tag's message and signature. It also accepts
lightweight tags. Creating and verifying a release tag belongs to the release
workflow.

The command selects the default remote and requires exactly one push destination.
It refuses mirror remotes. It pins the destination for the remote reads and the
push, including when the fetch URL differs. It reads the exact remote tag
without fetching or changing local tags.

| Remote tag | Result |
| --- | --- |
| Absent | Push the captured object to `refs/tags/NAME` and verify the remote object |
| Same object ID | Succeed without a push |
| Different object ID | Refuse without changing either tag |

Two annotated tags that point at the same commit can have different object IDs.
They conflict. A concurrent remote creation can also cause Git to reject the
push. The command never forces a tag update. It sends no branches or additional
tags, even when `push.followTags` or remote push refspecs are configured.
Submodule pushes are disabled for this operation.

Git hooks remain enabled. The pre-push hook receives the remote name and the
pinned URL. Its source-ref field is `OBJECT^{object}`, an expression for the captured
object that cannot name a branch. Changing the local
tag during that hook cannot change the transmitted object.

### Tag JSON and exit codes

`--json` includes `head` and `lastSync`, plus these fields:

| field | holds |
| --- | --- |
| `tag` | the requested tag name |
| `remote` | the default remote name |
| `destination` | its resolved push URL |
| `object` | the captured local object ID, without peeling an annotated tag |
| `pushed` | the object confirmed at the remote after a push; empty otherwise |
| `previous` | the remote object before the push; empty when absent |
| `refused` | `tag-conflict`, `remote-unreadable`, `publication-unconfirmed`, Git's rejection reason, or empty on success |

Exit 0 means the remote holds the requested object, either from this push or
already present. Exit 3 means a precondition failed. Invalid or missing tags,
symbolic tag refs and unsuitable remote configuration fail before the JSON
result exists. A conflicting or unreadable remote tag includes that result.

Exit 1 means the push failed or publication could not be confirmed.
The command checks the remote even when Git reports a push error. If the tag
is present, `pushed` contains its object ID and `refused` reports that publication
succeeded despite the error. A lost
connection during verification can leave the tag published with `pushed` empty
and `refused: "publication-unconfirmed"`. Check the remote before retrying.
`-q` suppresses the summary and progress while retaining JSON and failures.
