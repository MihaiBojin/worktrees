"""Argument parsing and output. Data on stdout, diagnostics on stderr."""

from __future__ import annotations

import argparse
import functools
import os
import shlex
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__, progress, render
from .errors import GitError, Refused
from .render import BLUE, BOLD, DIM, GREEN, RED, YELLOW, Cell, Row, table

if TYPE_CHECKING:  # names used in annotations, which never run
    from . import fast_forward, verdicts
    from . import repo as R
    from . import worktree as wt_mod


_NO_WORKTREES = "no worktrees besides the main checkout; gw add NAME makes one"


def _err(text: str) -> None:
    progress.line(text)


def _failed(message: str, kind: str) -> None:
    """Hand the audit log the refusal a command is about to end with, and
    which of `audit.FAILURES` it is."""
    from . import audit

    audit.failed(message, kind)


def _refuse(message: str, kind: str = "refused") -> None:
    """Print a refusal the command handles itself, and tell the audit log
    which kind it is: a handler that only printed would leave the run's end
    reading as a result the command reached."""
    _failed(message, kind)
    _err(render.fail(message))


def _warn(text: str) -> None:
    _err(render.warn(text))


def _require_head() -> R.Head:
    from . import repo as R

    resolved = R.head()
    if not resolved.ref:
        raise Refused(resolved.unresolved)
    return resolved


def _json(value: dict | list, *, indent: int | None = 2) -> str:
    import json

    from . import sync

    result = {"worktrees": value} if isinstance(value, list) else value
    return json.dumps({**result, **sync.envelope()}, indent=indent)


def _add_sync_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="sync state as data")
    p.add_argument("-q", "--quiet", action="store_true", help="omit the summary")
    p.add_argument("-v", "--verbose", action="store_true", help="print every command")


def run_sync(args: argparse.Namespace) -> int:
    from . import repo as R
    from . import sync
    from .git import options

    if sync.offline():
        raise Refused(f"gw sync uses the network, and {sync.OFFLINE} is set")
    options.verbose = args.verbose
    with progress.running(not args.quiet and not args.verbose):
        code, failures, warnings = sync.run()
    for message in failures:
        _err(render.fail(message))
    if not args.quiet:
        for message in warnings:
            _err(render.warn(message))
    if args.json:
        print(_json({}))
    elif not args.quiet:
        if not code:
            print("Sync complete." if R.remotes().lines else "No remote to sync.")
        _err(render.note(sync.head_line(R.head())))
    return code


def _refresh(
    args: argparse.Namespace, meanwhile: Callable[[], bool] | None = None
) -> bool:
    """Sync first when the shared evidence is due, and carry on if it fails.

    Its failures are warnings, since the command still runs on the evidence
    it has; quiet and JSON hide them, as they hide the stale line. With
    `meanwhile`, the sync runs on a thread while it does, and its answer is
    returned; the spinner waits until it is done, so it never draws over a
    question.
    """
    import threading

    from . import sync

    try:
        due = sync.due()
    except ValueError as exc:
        raise _Stop(str(exc), 2) from None
    if not due:
        return meanwhile() if meanwhile else False
    quiet = getattr(args, "quiet", False)
    spin = not quiet and not getattr(args, "verbose", False)
    answer = False
    if meanwhile is None:
        with progress.running(spin):
            _, failures, warnings = sync.run()
    else:
        done: dict = {}

        def work() -> None:
            try:
                done["out"] = sync.run()
            except BaseException as exc:  # raised again on the main thread
                done["exc"] = exc

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        answer = meanwhile()
        with progress.running(spin):
            thread.join()
        if "exc" in done:
            raise done["exc"]
        _, failures, warnings = done["out"]
    if not quiet and not getattr(args, "json", False):
        for message in (*failures, *warnings):
            _warn(message)
    return answer


def _notices(args: argparse.Namespace) -> None:
    """How fresh the evidence is. The never-synced line is on stderr under -q
    and --json too: a caller acting on these verdicts needs to know no sync
    stands behind them. -q and --json hide the rest."""
    from . import sync

    hushed = getattr(args, "json", False) or getattr(args, "quiet", False)
    for notice in sync.freshness(quiet=True) if hushed else sync.notices():
        _err(render.note(notice))


def _same(a: str, b: str) -> bool:
    """One directory under two spellings, or under a symlink."""
    return bool(a) and bool(b) and Path(a).resolve() == Path(b).resolve()


def _refuse_ambiguous(found: list[R.Worktree]) -> None:
    if len(found) > 1 and not sys.stdin.isatty():
        raise Refused(
            "ambiguous worktree name; use an exact path:\n"
            + "\n".join(w.path for w in found)
        )


def _records(
    head: Row, rows: list[render.Record], ink: render.Ink | None = None
) -> str:
    """A box of records, as wide as the terminal the stream is on allows."""
    stream = sys.stderr if ink is render.err else sys.stdout
    return render.records(head, rows, render.columns(stream), render.ruled(stream), ink)


def _verdict_table(rows: list[verdicts.Verdict]) -> str:
    """The assessment for worktree previews and pruning: each worktree's short
    answers on one line and its reasons under them. The path is in --json."""
    from . import prune

    head: Row = (
        Cell("BRANCH", BOLD),
        Cell("VERDICT", BOLD),
        Cell("REASON", BOLD),
        Cell("ELIGIBLE", BOLD),
    )
    body: list[render.Record] = [
        (
            (
                Cell(v.label, render.BRANCH),
                Cell(v.verdict, render.VERDICT.get(v.verdict, "")),
                Cell(v.reason),
                Cell("yes" if v.eligible else "no"),
            ),
            prune.details(v.evidence, v.facts, v.needs),
        )
        for v in rows
    ]
    return _records(head, body)


def _verdict_data(rows: list[verdicts.Verdict]) -> list[dict]:
    """Assessment fields shared by metadata and removal results."""
    return [
        {
            "verdict": v.verdict,
            "reason": v.reason,
            "needs": list(v.needs),
            "eligible": v.eligible,
            "proof": v.proof,
            "request": v.request,
            "protections": v.protections,
            "stashes": v.stashes,
            "branch": v.branch,
            "path": v.path,
            "why": v.why,
            "ignored": v.ignored,
            "ignoredPaths": list(v.ignored_paths),
            "sha": v.sha,
            "undo": v.undo,
        }
        for v in rows
    ]


def _counted(rows: list[verdicts.Verdict]) -> str:
    """How many of each verdict, in the verdicts' own colours."""
    eligible = sum(v.eligible for v in rows)
    return render.counted([v.verdict for v in rows]) + f"; {eligible} eligible"


def _note_needs(
    args: argparse.Namespace, rows: list[verdicts.Verdict], command: str = "gw prune"
) -> None:
    """Say which command makes the rows only a permission holds back eligible.

    The command stands on a line of its own, apart from the names of what it
    frees, which `gw prune` does not take. It keeps the values and the
    --keep-branch already passed, so running it loses none.
    """
    import textwrap

    from . import prune

    held = [v for v in rows if v.needs]
    if not held:
        return
    values = {value for v in held for value in v.needs} | args.permissions
    flags = prune.delete_flags(sorted(values), getattr(args, "keep_branch", False))
    one = len(held) == 1
    intro = (
        "1 worktree is held back only by a permission. To make it eligible, run:"
        if one
        else f"{len(held)} worktrees are held back only by a permission. "
        "To make them eligible, run:"
    )
    # Wrapped as plain names and painted after, so a code is never counted.
    width = render.columns(sys.stderr)
    names = textwrap.wrap(
        ", ".join(v.label for v in held),
        max((width or 10**6) - 9, 20),
        break_long_words=False,
        break_on_hyphens=False,
    )
    known = {v.label for v in held}
    listed = [
        ", ".join(render.branch(n) if n in known else n for n in line.split(", "))
        for line in names
    ]
    frees = ["frees: " + listed[0], *("       " + line for line in listed[1:])]
    run = render.advise(intro, "", f"{command} {flags}")
    _err("")
    _err(render.note("\n".join([run, "", *frees])))
    _err("")


def add_status_flags(p: argparse.ArgumentParser) -> None:
    """Filter assessment rows by verdict."""
    p.add_argument(
        "--only",
        action="append",
        choices=render.VERDICTS,
        metavar="VERDICT",
        help="show only rows with this verdict (remove or keep); repeat for both",
    )


def _only(args: argparse.Namespace, rows: list) -> list:
    """The rows --only asks for, all of them without it."""
    wanted = getattr(args, "only", None)
    return [v for v in rows if v.verdict in wanted] if wanted else rows


def _offerable(path: str) -> bool:
    """Can this path be one line of `--complete` output?

    The protocol is one row a line, `label<TAB>path`, and both shells split
    records on the newline. So a path holding one arrives as two rows and its
    tail becomes a candidate of its own. A tab is fine: both split a row at
    the first one, so a tab inside the path lands in the description.

    A filename may hold any byte but NUL and `/`. Nothing here makes such a
    path, since `gw add` derives it from a branch name and git refuses a newline
    in a ref, so this only ever skips a worktree added by hand.
    """
    return "\n" not in path


def _explain() -> int:
    """Every git command the program can issue."""
    from . import (  # noqa: F401
        branches,
        fast_forward,
        merged,
        new_branch,
        prune,
        push,
        repo,
        states,
        update,
        verdicts,
        worktree,
    )
    from .git import RULES, commands

    rows: list[Row] = [(Cell(""), Cell("COMMAND", BOLD), Cell("GIT", BOLD))]
    for c in commands():
        rows.append(
            (
                Cell("!", RED) if c.mutates else Cell(" "),
                Cell(c.name, BOLD),
                Cell("git " + " ".join(c.shape)),
            )
        )
    print(table(rows))
    print()
    # Generated from the guard itself. The footer used to be a sentence
    # written by hand in this file, and it fell a rule behind the moment one
    # was added.
    import textwrap

    named = [rule.named for rule in RULES]
    listed = ", ".join(named[:-1]) + " and " + named[-1]
    print(
        textwrap.fill(
            "! takes the repository's shared refs and runs serially. The guard "
            f"refuses these outright, whatever flags are passed: {listed}.",
            width=76,
            subsequent_indent="  ",
        )
    )
    return 0


# --------------------------------------------------------------------------
# the assessment both commands share
# --------------------------------------------------------------------------


def _add_delete_flags(p: argparse.ArgumentParser, checkout: bool = False) -> None:
    """`checkout` adds the value only a worktree can need."""
    p.add_argument(
        "--delete",
        action="append",
        choices=(
            "empty",
            "stashes",
            "closed",
            "reflog",
            *(("stale-lock",) if checkout else ()),
            "all",
        ),
        default=[],
        metavar="VALUE",
        help="permit an empty branch (empty), the branch's stashes (stashes), a "
        "request closed unmerged (closed), commits only a reflog holds (reflog), "
        + ("a lock whose holder has exited (stale-lock), " if checkout else "")
        + "or every one (all); repeat to combine",
    )


def _add_assess_flags(p: argparse.ArgumentParser) -> None:
    _add_delete_flags(p, checkout=True)
    p.add_argument(
        "--json", action="store_true", help="assess as JSON; --yes approves removal"
    )
    p.add_argument("-q", "--quiet", action="store_true", help="verdicts only")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every git command"
    )
    p.add_argument(
        "--explain", action="store_true", help="print every git command and exit"
    )


class _Stop(Exception):
    """A refusal with an exit code, raised where the reason is known."""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


def _assess(
    args: argparse.Namespace,
    judge: Callable[..., list[verdicts.Verdict]] | None = None,
    ask_forge: bool | None = None,
) -> tuple[list[verdicts.Verdict], list[R.Worktree], str, str, list[R.Worktree]]:
    """`_judge_all`, with a spinner on stderr saying what it is checking."""
    with progress.running(not args.quiet and not args.verbose):
        return _judge_all(args, judge, ask_forge)


def _judge_all(
    args: argparse.Namespace,
    judge: Callable[..., list[verdicts.Verdict]] | None,
    ask_forge: bool | None,
) -> tuple[list[verdicts.Verdict], list[R.Worktree], str, str, list[R.Worktree]]:
    """Resolve the local head ref and judge every worktree.

    The one path every command takes, so `prune` can only ever act on what
    `status` printed. `judge` is how `remove` asks for the one you stand in
    to be judged like any other, having stepped out of it first.
    """
    from . import repo as R
    from . import verdicts

    head, head_branch, _ = _assessment_head(args)

    only = getattr(args, "branch", "")
    permissions: frozenset[str] = getattr(args, "permissions", frozenset())
    keep_branch = getattr(args, "keep_branch", False)
    records = R.worktrees()
    # Cached forge evidence can settle a branch whose stacked changes differ
    # from the head branch's final content.
    if ask_forge is None:
        ask_forge = True
    rows = (
        judge(
            only,
            head,
            head_branch,
            ask_forge=ask_forge,
            permissions=permissions,
            keep_branch=keep_branch,
        )
        if judge
        else verdicts.assess(
            records,
            only,
            head,
            head_branch,
            ask_forge=ask_forge,
            # Targeted removal supplies its own candidate assessment.
            include_main=True,
            permissions=permissions,
        )
    )
    return rows, verdicts.stale(records), head, head_branch, records


def _assessment_head(args: argparse.Namespace) -> tuple[str, str, str]:
    """Resolve the shared assessment target without fetching."""
    from . import repo as R

    remote = R.remote()
    resolved = R.head()
    return resolved.ref or "", resolved.branch, remote


# --------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------


def run_preview(args: argparse.Namespace) -> int:
    """Say what is here. Nothing in this path removes anything."""

    from . import layout, prune
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()

    rows, stale, head, _, records = _assess(args)
    go = prune.removable(rows)

    # Every repository beside this one shares the same `.worktrees` root, and
    # nothing else says which of the directories there are somebody else's.
    # `worktrees` puts the main checkout first, so records[0] is it.
    main = records[0].path if records else ""
    others = layout.neighbours(main, [w.path for w in records]) if main else 0

    if args.json:
        print(
            _json(
                {
                    "head": head,
                    "stale": [w.path for w in stale],
                    # How many worktrees under the shared root are a
                    # sibling repository's. Nothing here reads or removes
                    # them; a caller counting directories needs to know
                    # they are not all this repository's.
                    "neighbours": others,
                    # `ignored`, `ignoredPaths` and `sha` are fields rather
                    # than facts to parse back out of `why`. A caller showing
                    # what a removal deletes wants the count and the paths,
                    # not a sentence that happens to contain them, and the
                    # sha is what the verdict was formed against.
                    "verdicts": _verdict_data(_only(args, rows)),
                },
                indent=2,
            )
        )
        return 0

    print(_verdict_table(_only(args, rows)))

    if args.quiet:
        return 0

    # Every row counted, --only or not, so a filtered table still says what
    # it is not showing.
    print()
    print(_counted(rows))
    if len(rows) < 2:
        _err(render.note(_NO_WORKTREES))
    if stale:
        _warn(
            f"{len(stale)} stale record(s) for directories that are gone; "
            "approved pruning clears them"
        )
    if others:
        root = layout.worktrees_root(main)
        _err(
            render.note(
                f"{others} worktree(s) under {root} belong to another repository"
            )
        )
    _note_needs(args, rows)
    if go:
        # With the values that made them eligible, or it removes fewer.
        command = " ".join(
            filter(None, ("gw prune", prune.delete_flags(args.permissions), "--yes"))
        )
        said = f"To remove the {len(go)} marked removable, run:"
        _err(render.note(render.advise(said, "", command)))
    return 0


# --------------------------------------------------------------------------
# prune
# --------------------------------------------------------------------------


def run_prune(args: argparse.Namespace) -> int:
    """Assess worktrees and remove eligible targets after approval."""

    from . import prune
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()

    if args.table:
        render.out.on = False
        render.plain = True
    if args.only or (
        not args.yes and (args.json or args.table or not sys.stdin.isatty())
    ):
        return run_preview(args)

    # git's own bookkeeping for worktrees whose directories somebody removed
    # by hand. A stale record answers for a directory that is not there, and
    # neither command may propose removing one.
    _require_head()
    prune.worktree_prune()

    rows, *_ = _assess(args)
    go = prune.removable(rows)

    if not args.json:
        print(_verdict_table(rows), flush=True)

    if not go:
        # The reason each one stayed, here, rather than the name of the
        # command that would have printed it.
        if args.json:
            print(
                _json(
                    {"verdicts": _verdict_data(rows), "removed": [], "failed": 0},
                    indent=2,
                )
            )
        else:
            if not args.quiet:
                print()
                print(f"nothing to remove; {_counted(rows)}")
                if len(rows) < 2:
                    _err(render.note(_NO_WORKTREES))
                _note_needs(args, rows)
        return 0

    if not args.quiet:
        _note_needs(args, rows)

    # What goes, and what puts it back, before anything does. On stderr with
    # the rest of the diagnostics, so stdout carries the result alone;
    # --quiet and --yes do not silence it.
    prune.plan(go, _err)

    # A Refused from here goes to _dispatch, which exits 3 for every refusal.
    # No terminal is one condition, so it is one code wherever it is met.
    if not args.yes and not prune.confirm(
        prune.deletions(go), never=prune.never_synced(go)
    ):
        _err(render.note("nothing removed"))
        return 0

    outcomes = prune.sweep(go, _err, spin=not args.quiet and not args.verbose)
    failed = sum(bool(o.failed) for o in outcomes)
    removed = [v.label for v, o in zip(go, outcomes, strict=True) if o.worktree_removed]
    if args.json:
        print(
            _json(
                {
                    "verdicts": _verdict_data(rows),
                    "removed": removed,
                    "failed": failed,
                    "outcomes": [vars(o) for o in outcomes],
                },
                indent=2,
            )
        )
    elif failed:
        _err(
            render.fail(
                f"{failed} of {len(go)} could not be removed; each said why above"
            )
        )
    else:
        names = ", ".join(render.out(v.label, render.BRANCH) for v in go)
        print(f"removed {len(go)} worktree(s): {names}")
    return 1 if failed else 0


# --------------------------------------------------------------------------
# branch create
# --------------------------------------------------------------------------


def _add_new_branch_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "name", nargs="?", default="", metavar="NAME", help="the branch to start"
    )
    p.add_argument(
        "--here",
        action="store_true",
        help="start from the commit this checkout is on, without syncing",
    )
    p.add_argument("--json", action="store_true", help="the result as data")
    p.add_argument(
        "-q", "--quiet", action="store_true", help="omit summaries and progress"
    )
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every git command"
    )
    p.add_argument(
        "--explain", action="store_true", help="print every git command and exit"
    )


def _stack_question(args: argparse.Namespace) -> str:
    """The question to ask before starting NAME, or nothing to ask.

    Only a person at a terminal standing on a branch other than the head
    branch has a choice to make: on the head branch, stacking and starting
    from the head ref are the same thing.
    """
    from . import repo as R

    if args.json or not sys.stdin.isatty():
        return ""
    current = R.current_branch().value
    head = R.head()
    if not current or not head.branch or current == head.branch:
        return ""
    return render.ask(f"stack {args.name} on {current}, not {head.branch}?", "[y/N]")


def run_new_branch(args: argparse.Namespace) -> int:

    from . import new_branch, pick
    from . import repo as R
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()
    if not args.name:
        # The program the caller typed, so `worktrees branch create` does not
        # answer with the name of its own alias.
        return _needs(args, "NAME")

    try:
        new_branch.check(args.name)
        if args.here:
            base = new_branch.here()
        else:
            question = _stack_question(args)
            stack = _refresh(args, (lambda: pick.yes(question)) if question else None)
            _notices(args)
            base = new_branch.here() if stack else ""
        started = new_branch.create(args.name, base=base)
    except new_branch.Refusal as exc:
        _refuse(str(exc))
        return 1

    if args.json:
        print(
            _json(
                {"branch": started.branch, "base": started.base, "sha": started.sha},
                indent=2,
            )
        )
    else:
        print(
            f"{render.out(started.branch, render.BRANCH)} from "
            f"{render.out(R.ref_name(started.base), BLUE)} at "
            f"{render.out(started.sha, YELLOW)}"
        )
    return 0


# --------------------------------------------------------------------------
# fast-forward
# --------------------------------------------------------------------------


def _add_fast_forward_flags(p: argparse.ArgumentParser) -> None:
    # Not `name`: _dispatch reads an empty `name` as a missing argument and
    # skips the preflight, and this one is optional.
    p.add_argument(
        "new_name",
        nargs="?",
        default="",
        metavar="NAME",
        help="the branch a finished one moves to; a dated copy of its name "
        "when omitted",
    )
    p.add_argument(
        "--from",
        dest="start",
        default="",
        metavar="REF",
        help="start that branch from this branch or commit, not the head ref",
    )
    p.add_argument(
        "--autostash",
        action="store_true",
        help="carry uncommitted changes across, through git's own autostash",
    )
    p.add_argument(
        "--continue",
        dest="resume",
        action="store_true",
        help="continue the stopped rebase, keeping each commit's message",
    )
    p.add_argument("--json", action="store_true", help="the result as data")
    p.add_argument(
        "-q", "--quiet", action="store_true", help="omit summaries and progress"
    )
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every git command"
    )
    p.add_argument(
        "--explain", action="store_true", help="print every git command and exit"
    )


def _offline_retry(args: argparse.Namespace) -> str:
    """The line ending a refusal for want of live evidence: the same run, offline."""
    from . import sync

    return f"Run: {sync.OFFLINE}=1 {args.typed}"


def _fetch_due(args: argparse.Namespace) -> None:
    """Fetch the default remote before fast-forward decides, when one is due.

    A failed fetch is a refusal rather than a warning: fast-forward moves
    branches on what the fetch brings. It fetches the default remote and no
    forge evidence, which it asks for itself.
    """
    from . import sync

    if not sync.due():
        return
    quiet = args.quiet or args.verbose
    with progress.running(not quiet):
        failures, warnings = sync.fetch()
    if failures:
        raise _Stop("\n".join([*failures, _offline_retry(args)]), 1)
    if not args.quiet and not args.json:
        for message in warnings:
            _warn(message)


def run_fast_forward(args: argparse.Namespace) -> int:

    from . import fast_forward as ff
    from . import new_branch, sync
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()
    if args.resume:
        if args.new_name or args.start:
            raise _Stop("--continue takes no NAME or --from", 2)
        if not ff.stopped_rebase():
            _refuse("no rebase is stopped in this checkout")
            return 1
        continued = ff.rebase_continue()
        said = continued.err.strip() or continued.out.strip()
        if not continued and said and not args.quiet:
            _warn(f"git rebase --continue exited {continued.code}:\n{said}")

    try:
        moved = ff.fast_forward(
            args.new_name,
            args.start,
            autostash=args.autostash,
            live=not sync.offline(),
        )
    except ff.Unfetched as exc:
        _refuse(f"{exc}\n{_offline_retry(args)}")
        return 1
    except new_branch.Refusal as exc:
        _refuse(str(exc))
        return 1

    _audit_moved(moved)
    if args.json:
        print(_json(moved.data(), indent=2))
    else:
        _published(moved)
    if moved.result == ff.CONFLICT:
        # On stderr whatever the format, as every failure is: --json has
        # already put the same facts on stdout.
        _stopped(moved)
        if not args.json:
            _stashes(moved)
        return 1
    if moved.result == ff.STASH_CONFLICT:
        _unapplied(moved)
        if not args.json:
            _stashes(moved)
        return 1
    if not args.json:
        print(_moved(moved))
        _stashes(moved)
    return 0


def _published(moved: fast_forward.Moved) -> None:
    """What the run wrote to the forge and the remote, or why it did not."""
    from . import fast_forward as ff
    from . import repo as R

    for line in ff.notices(moved.retargeted, moved.rescued):
        left = moved.rescued and not moved.rescued["url"]
        _err((render.warn if left and "gained" in line else render.note)(line))
    remote = R.remote()
    if moved.pushed:
        _err(
            render.note(
                f"pushed {render.branch(moved.branch)} to {remote} at {moved.pushed}"
            )
        )
    if moved.unpushed:
        _err(
            render.warn(
                f"{render.branch(moved.branch)} was not pushed to {remote}: "
                f"{moved.unpushed}"
            )
        )


def _audit_moved(moved: fast_forward.Moved) -> None:
    """Record where a run left the branch, and the line that keeps the
    commit it stood on reachable under a name.

    The result carries short shas, which is what a person reads. A log read
    a month later wants the whole one, so both ends are resolved here.
    """
    from . import audit

    if not audit.active():
        return
    from . import prune

    def full(short: str) -> str:
        try:
            return prune.sha_of(f"{short}^{{commit}}").value if short else ""
        except GitError:
            return ""

    was, now = full(moved.previous_sha), full(moved.sha)
    restore = []
    if was and was != now:
        argv = ["git", "branch", f"rescue-{was[:7]}", was]
        restore.append(
            {
                "kind": "previous-tip",
                "sha": was,
                "of": moved.previous or moved.branch,
                "branch": f"rescue-{was[:7]}",
                "argv": argv,
                "command": shlex.join(argv),
            }
        )
    audit.record(
        "fast-forward.outcome",
        **moved.data(),
        previous_full_sha=was,
        full_sha=now,
        restore=restore,
        undo=[row["command"] for row in restore],
    )


def _unapplied(moved: fast_forward.Moved) -> None:
    """Uncommitted work that did not re-apply, the files it conflicts in, and
    the sha that puts it back."""
    files = "".join(f"\n  {path}" for path in moved.paths)
    _err(
        render.fail(
            "the uncommitted changes did not re-apply cleanly on "
            f"{render.branch(moved.branch)}, and left conflicts in:{files}"
        )
    )
    if moved.stash:
        _err(
            render.note(
                render.advise(
                    f"the changes are also kept on the stash list as {moved.stash}",
                    "Resolve the files, or restore them and run:",
                    f"git stash apply {moved.stash}",
                )
            )
        )


def _stashes(moved: fast_forward.Moved) -> None:
    """A partly merged or rotated branch's stashes: where each one made after
    the merged part went, or why it stayed."""
    if not moved.stashes:
        return
    after = sum(1 for entry in moved.stashes if entry["after"])
    listed = "".join(
        f"\n  {entry['sha']} {entry['subject']}"
        + (f"  moved as {entry['moved']}" if entry["moved"] else "")
        + (f"  kept: {entry['kept']}" if entry["kept"] else "")
        for entry in moved.stashes
    )
    _err(
        render.note(
            f"{len(moved.stashes)} stash(es) match the branch, {after} made after "
            f"the merged part:{listed}"
        )
    )


def _stopped(moved: fast_forward.Moved) -> None:
    """The commit a rebase stopped at, the files to fix, and the two ways on."""
    at = f" at {moved.stopped_at} ({moved.subject})" if moved.stopped_at else ""
    stopped = f"{render.branch(moved.branch)} stopped rebasing onto {moved.base}{at}"
    if moved.paths:
        files = "".join(f"\n  {path}" for path in moved.paths)
        _err(render.fail(f"{stopped}, with conflicts in:{files}"))
    else:
        _err(render.fail(f"{stopped}, with no conflicts left unstaged"))
    _err(
        render.note(
            render.advise(
                "resolve each file and git add it, then run:",
                "",
                "git rebase --continue",
            )
            + "\n\n"
            + render.advise(
                f"Or put {render.branch(moved.branch)} back at {moved.previous_sha}:",
                "",
                "git rebase --abort",
            )
        )
    )


def _moved(moved: fast_forward.Moved) -> str:
    """Where HEAD stood before the run and stands after: branch, sha, note."""
    from . import fast_forward as ff
    from . import repo as R

    base = R.ref_name(moved.base)
    now: dict[str, str] = {
        ff.CURRENT: f"already on {base}",
        ff.FAST_FORWARDED: f"fast-forwarded by {_commits(moved.behind)} to {base}",
        ff.REBASED: f"rebased onto {base}",
        ff.ROTATED: f"new, from {base}",
    }
    note = now[moved.result]
    if moved.adopted:
        note = f"moved to {R.ref_name(moved.adopted)}, its commits rewritten there"
    if moved.carried:
        note += f", carrying {_commits(moved.carried)} after {moved.boundary}"
    if moved.ahead and not moved.carried:
        note += f", {_commits(moved.ahead)} of its own"
    after = (
        Cell("now", BOLD),
        Cell(moved.branch, render.BRANCH),
        Cell(moved.sha, YELLOW),
        Cell(note, DIM),
    )
    if moved.result == ff.CURRENT:
        return table([after])
    was = {
        ff.FAST_FORWARDED: "",
        ff.REBASED: f"{_commits(moved.behind)} behind {base}",
        ff.ROTATED: (
            f"kept, finished up to {moved.boundary}: {moved.why}"
            if moved.carried
            else f"kept, finished: {moved.why}"
        ),
    }
    before = (
        Cell("was", DIM),
        Cell(moved.previous, render.BRANCH),
        Cell(moved.previous_sha, YELLOW),
        Cell(was[moved.result], DIM),
    )
    return table([before, after])


def _commits(n: int) -> str:
    return f"{n} commit" if n == 1 else f"{n} commits"


# --------------------------------------------------------------------------
# push
# --------------------------------------------------------------------------


def _add_update_flags(p: argparse.ArgumentParser) -> None:
    action = p.add_mutually_exclusive_group()
    action.add_argument(
        "--continue",
        dest="action",
        action="store_const",
        const="continue",
        help="commit the resolved update",
    )
    action.add_argument(
        "--abort",
        dest="action",
        action="store_const",
        const="abort",
        help="restore the pre-update checkout",
    )
    p.add_argument("--json", action="store_true", help="the result as data")


def run_update(args: argparse.Namespace) -> int:
    from . import audit, update

    result = update.update(args.action)
    audit.record("update.outcome", **result)
    print(_json(result) if args.json else f"{result['branch']}: {result['result']}")
    return int(result["result"] == "conflict")


def _add_push_flags(p: argparse.ArgumentParser) -> None:
    mode = p.add_mutually_exclusive_group()
    p.add_argument("--to", metavar="NAME", help="push to remote branch NAME")
    mode.add_argument("--tag", metavar="NAME", help="publish one existing local tag")
    mode.add_argument(
        "--ff-only", action="store_true", help="require a fast-forward push"
    )
    mode.add_argument(
        "--replace",
        action="store_true",
        help="push over commits only the remote copy holds, once each is checked",
    )
    p.add_argument("--json", action="store_true", help="the result as data")
    p.add_argument(
        "-q", "--quiet", action="store_true", help="omit the summary and progress"
    )
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every git command"
    )
    p.add_argument(
        "--explain", action="store_true", help="print every git command and exit"
    )


def run_push(args: argparse.Namespace) -> int:
    from . import audit
    from . import push as P
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()
    code, message = 0, ""
    try:
        with progress.running(not args.quiet and not args.verbose):
            result: P.Pushed | P.TagPushed = (
                P.push_tag(args.tag)
                if args.tag is not None
                else P.push(args.replace, ff_only=args.ff_only, to=args.to)
            )
    except P.Withheld as exc:
        code, message, result = 3, str(exc), exc.result
    except P.Rejected as exc:
        code, result = 1, exc.result
        if isinstance(result, P.TagPushed):
            message = f"push to {result.remote} failed: {result.refused}"
        else:
            branch = render.branch(result.destination)
            message = f"{result.remote} refused {branch}: {result.refused}"
        if result.refused.startswith("publication-unconfirmed"):
            message += (
                "; the tag may have been published; verify the remote before retrying"
            )
    if isinstance(result, P.TagPushed):
        audit.record("push-tag.outcome", **result.data())
        target = render.ref(result.tag)
    else:
        audit.record(
            "push.outcome", ff_only=args.ff_only, replace=args.replace, **result.data()
        )
        target = render.branch(result.branch)
    if args.json:
        print(_json(result.data()))
    if code:
        _refuse(message, "refused" if code == 3 else "git")
        return code
    if not args.json and not args.quiet:
        sha = render.out(result.pushed[:7] or result.previous[:7], YELLOW)
        where = f"{target} to {result.remote}"
        if isinstance(result, P.Pushed) and result.destination != result.branch:
            where += f"/{result.destination}"
        print(f"pushed {where} at {sha}" if result.pushed else f"{where} is at {sha}")
    return 0


# --------------------------------------------------------------------------
# ci
# --------------------------------------------------------------------------


def _review_number(text: str) -> int:
    if not text.isdigit() or not int(text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a pull request number")
    return int(text)


def _add_check_ci_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "number",
        nargs="?",
        type=_review_number,
        metavar="NUMBER",
        help="the pull or merge request; the current branch's without one",
    )
    p.add_argument("--json", action="store_true", help="the snapshot as data")
    p.add_argument(
        "--wait",
        action="store_true",
        help="read again every 30 seconds until no check is running, "
        "for up to 30 minutes",
    )
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every forge command"
    )


def _add_ci_retry_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "number",
        nargs="?",
        type=_review_number,
        metavar="NUMBER",
        help="the pull request to watch",
    )
    p.add_argument(
        "--commit",
        type=_head_sha,
        metavar="SHA",
        help="watch one workflow on a commit instead; needs --workflow",
    )
    p.add_argument(
        "--workflow",
        default="",
        metavar="FILE",
        help="the workflow's file name, such as tests.yml",
    )
    p.add_argument(
        "--wait",
        action="store_true",
        help="keep going until the checks pass, one fails, or 24 hours pass "
        "without a runner",
    )
    p.add_argument(
        "--list",
        action="store_true",
        help="print what is being watched, in every repository, and exit",
    )
    p.add_argument("--json", action="store_true", help="the answer as data")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every forge command"
    )


def run_ci_retry(args: argparse.Namespace) -> int:
    from . import ci_retry, sync
    from .git import options

    if args.list:
        if args.number is not None or args.commit or args.workflow or args.wait:
            raise _Stop("gw ci-retry --list takes no other argument than --json", 2)
        watched = ci_retry.load()
        if args.json:
            print(_json({"watched": watched}))
        else:
            for name, entry in sorted(watched.items()):
                due = f", next {entry['next']}" if entry.get("next") else ""
                print(f"{name}: {entry.get('state')}{due}, in {entry.get('path')}")
        return 0
    if (args.number is None) == (args.commit is None):
        raise _Stop("gw ci-retry takes a pull request number or --commit SHA", 2)
    if args.commit and not args.workflow:
        raise _Stop("gw ci-retry --commit needs --workflow FILE", 2)
    if sync.offline():
        raise Refused(f"gw ci-retry uses the forge, and {sync.OFFLINE} is set")
    options.verbose = args.verbose

    def reader() -> dict:
        return ci_retry.step(args.number, args.commit or "", args.workflow)

    result = ci_retry.wait(reader) if args.wait else reader()
    if args.json:
        print(_json(result))
        return 0
    target = f"#{args.number}" if args.number is not None else args.commit[:7]
    due = f", next {result['next']}" if result["next"] else ""
    print(f"{target} at {result['sha'][:7]}: {result['state']}{due}")
    for run in result["reran"]:
        print(f"reran {run}")
    for job in result["jobs"]:
        why = "no runner" if job["noRunner"] else job["conclusion"]
        print(f"{job['name']}: {why} {job['link']}")
    return 0


def _add_merge_ready_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "numbers",
        nargs="*",
        type=_review_number,
        metavar="NUMBER",
        help="the open pull requests to process",
    )
    p.add_argument("--all", action="store_true", help="process all open pull requests")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--wait", action="store_true", help="wait for this set of reviews"
    )
    mode.add_argument(
        "--watch",
        type=int,
        metavar="SECONDS",
        help="repeat --all after this many seconds, including new reviews",
    )
    p.add_argument("--json", action="store_true", help="one JSON report per pass")


def run_merge_ready(args: argparse.Namespace) -> int:
    from . import merge_ready, sync

    if args.all == bool(args.numbers):
        raise _Stop("gw merge-ready takes pull request numbers or --all", 2)
    if len(set(args.numbers)) != len(args.numbers):
        raise _Stop("name each pull request once", 2)
    if args.watch is not None and (not args.all or args.watch < 1):
        raise _Stop("--watch needs --all and a positive interval in seconds", 2)
    if sync.offline():
        raise Refused(f"gw merge-ready uses the forge, and {sync.OFFLINE} is set")
    for report in merge_ready.passes(args.numbers, args.wait, args.watch):
        if args.json:
            print(_json(report, indent=None), flush=True)
        else:
            for row in report["results"]:
                detail = row.get("reason") or row.get("message") or row.get("sha") or ""
                print(f"#{row['number']} {row['status']} {detail}".rstrip(), flush=True)
        states = {row["status"] for row in report["results"]}
        if states.intersection({"refused", "pending", "failed"}):
            return 3
        if "repair" in states:
            return 1
    return 0


def _queue_interval(value: str) -> int:
    import re

    match = re.fullmatch(r"([0-9]+)([smh])", value)
    if not match:
        raise argparse.ArgumentTypeError("use a duration such as 30s, 5m or 1h")
    return int(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2]]


def _queue_flags(command: str, p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="print a JSON report")
    if command == "repos":
        p.add_argument("action", choices=("allow", "disallow", "list"))
        p.add_argument("repository", nargs="?", metavar="HOST/OWNER/REPO")
    elif command == "scope":
        p.add_argument(
            "--mine",
            action="store_true",
            help="discover my open reviews across repositories",
        )
        p.add_argument("--host", action="append", help="limit discovery to this host")
    elif command == "label":
        from .queue_policy import LABELS

        p.add_argument("numbers", nargs="*", type=_review_number, metavar="NUMBER")
        p.add_argument(
            "-a",
            "--all",
            action="store_true",
            help="label all open reviews in the checkout",
        )
        for label in LABELS:
            p.add_argument(
                "--" + label,
                action="append_const",
                const=label,
                dest="labels",
                help="add worktrees:" + label,
            )
    else:
        p.add_argument("--repo", help="limit this run to one allowed HOST/OWNER/REPO")
        interval = p.add_mutually_exclusive_group()
        interval.add_argument(
            "--every",
            dest="interval",
            type=_queue_interval,
            metavar="DURATION",
            help="repeat after each pass, for example 30s, 5m or 1h",
        )
        interval.add_argument(
            "--watch",
            dest="interval",
            type=int,
            metavar="SECONDS",
            help="repeat after this many seconds",
        )


def run_queue(args: argparse.Namespace) -> int:
    import json

    from . import queue_policy, queued, sync

    def report(rows: list[dict]) -> int:
        if args.json:
            print(json.dumps({"results": rows}), flush=True)
        else:
            for row in rows:
                target = row.get("url") or row["repository"]
                detail = row.get("reason") or row.get("sha") or ""
                print(f"{target} {row['status']} {detail}".rstrip(), flush=True)
        states = {r["status"] for r in rows}
        if states & {"error", "pending", "refused", "failed"}:
            return 3
        if states & {"repair", "conflict", "rebase"}:
            return 1
        return 0

    command = args.subcommand
    if command == "repos":
        if (args.action == "list") == bool(args.repository):
            raise _Stop("allow and disallow take one repository, list takes none", 2)
    elif command == "scope" and args.host and not args.mine:
        raise _Stop("--host needs --mine", 2)
    elif command == "label":
        if args.all == bool(args.numbers) or not args.labels:
            raise _Stop("name reviews or pass --all and select at least one label", 2)
        if {"queued", "donotqueue"} <= set(args.labels):
            raise _Stop("choose --queued or --donotqueue", 2)
    elif command == "run" and args.interval is not None:
        import threading

        if not 0 < args.interval <= threading.TIMEOUT_MAX:
            raise _Stop("use a positive interval within the system timer limit", 2)
    if sync.offline() and not (command == "repos" and args.action != "allow"):
        raise Refused(f"gw q {command} needs the forge and {sync.OFFLINE} is set")
    if command == "repos":
        if args.action != "list":
            queue_policy.configure(args.repository, args.action == "allow")
        return report(
            [
                {"repository": name, "status": "allowed"}
                for name in sorted(queue_policy.allowed())
            ]
        )
    if command == "scope":
        return report(
            queued.discover(args.host or []) if args.mine else queued.sweep(False)
        )
    if command == "label":
        project = queue_policy.Project(queued.current())
        return report(queued.mark(project, args.numbers, args.labels))
    for rows in queued.passes(args.interval, args.repo):
        code = report(rows)
        if code:
            return code
    return 0


def _head_sha(text: str) -> str:
    from .ci import _SHA

    if not _SHA.fullmatch(text):
        raise argparse.ArgumentTypeError("expected a full head commit SHA")
    return text


def _add_merge_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "number",
        nargs="+",
        type=_review_number,
        metavar="NUMBER",
        help="the pull requests to merge, bottom first",
    )
    p.add_argument(
        "--match-head-commit",
        type=_head_sha,
        metavar="SHA",
        help="refuse unless NUMBER is still at this head commit",
    )
    p.add_argument("--subject", help="the merge commit subject, with one NUMBER")
    p.add_argument(
        "--body-file",
        type=Path,
        metavar="FILE",
        help="read the merge commit body from FILE, with one NUMBER",
    )
    p.add_argument("--json", action="store_true", help="the merge outcome as data")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every forge command"
    )


_MERGE_EXIT = {"merged": 0, "enqueued": 0, "head-moved": 4, "refused": 3}


def run_merge(args: argparse.Namespace) -> int:
    from . import audit, pr_merge, sync
    from .git import options

    numbers = args.number
    if len(set(numbers)) != len(numbers):
        raise _Stop("name each pull request once", 2)
    single = (args.match_head_commit, args.subject, args.body_file)
    if len(numbers) > 1 and any(value is not None for value in single):
        raise _Stop(
            "--match-head-commit, --subject and --body-file take one NUMBER; "
            "with several, gw reads each head and builds each message",
            2,
        )
    body = None
    if args.body_file is not None:
        try:
            body = args.body_file.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise _Stop(str(exc), 2) from None
    if sync.offline():
        raise Refused(f"gw merge uses the forge, and {sync.OFFLINE} is set")
    options.verbose = args.verbose
    if len(numbers) == 1:
        head = args.match_head_commit or pr_merge.head(numbers[0])
        result = pr_merge.merge(numbers[0], head, args.subject, body)
        results = [{"number": numbers[0], "head": head, **result}]
    else:
        results = pr_merge.ship(numbers)
    for each in results:
        audit.record("merge.outcome", **each)
    last = results[-1]
    if args.json and len(numbers) == 1:
        print(_json(result))
    elif args.json:
        merged = [m for each in results for m in each["merged"]]
        print(
            _json(
                {
                    "status": last["status"],
                    "results": results,
                    "merged": merged,
                    "remaining": last["remaining"],
                }
            )
        )
    else:
        _print_merges(results)
    for each in results:
        for warning in each["warnings"]:
            _warn(warning)
        for row in each["branches"]:
            _err(_branch_note(row))
        if each["message"]:
            _err(
                render.fail(each["message"])
                if each["status"] in ("failed", "refused")
                else render.note(each["message"])
            )
    return _MERGE_EXIT.get(last["status"], 1)


_CHECKS_INK = {"passed": GREEN, "failed": RED, "pending": YELLOW, "blocked": YELLOW}


def _print_merges(results: list[dict]) -> None:
    """A line for each merge call, then, when the calls carried more pull
    requests than they name or left any open, a row for each."""
    for each in results:
        print(
            f"#{each['number']}: {each['status']}"
            + (f" {each['sha']}" if each["sha"] else "")
        )
    merged = [m for each in results for m in each["merged"]]
    remaining = results[-1]["remaining"]
    if len(merged) <= len(results) and not remaining:
        return
    heading = ("PR", "STATE", "SHA", "BASE", "MERGE STATE", "CHECKS")
    rows: list[Row] = [tuple(Cell(word, BOLD) for word in heading)]
    rows += [
        (
            Cell(f"#{m['number']}"),
            Cell("merged", GREEN),
            Cell((m["sha"] or "")[:7], YELLOW),
            Cell(""),
            Cell(""),
            Cell(""),
        )
        for m in merged
    ]
    rows += [
        (
            Cell(f"#{r['number']}"),
            Cell("open", DIM),
            Cell(r["headSha"][:7], YELLOW),
            Cell(r["baseRef"], render.BRANCH),
            Cell(r["mergeStateStatus"]),
            Cell(r["checksState"], _CHECKS_INK.get(r["checksState"], "")),
        )
        for r in remaining
    ]
    print(table(rows))


def _branch_note(row: dict) -> str:
    """What happened to one local branch of the stack above a merge."""
    branch = render.branch(row["branch"])
    number = row["number"]
    if row["result"] == "moved":
        return render.note(
            f"{branch} moved from {row['from'][:7]} to {row['to'][:7]}, "
            f"the copy GitHub rewrote for #{number}"
        )
    if row["result"] == "checked-out":
        return render.warn(
            f"{branch} is checked out in {row['path']}, so it stays where it "
            f"was.\nRun: gw fast-forward, in {row['path']}"
        )
    if row["result"] == "not-rewritten":
        return render.warn(
            f"GitHub has not rewritten {branch} for #{number} yet, so it stays "
            "where it was"
        )
    return render.warn(
        f"{branch} stands at {row['from'][:7]}, not at the head #{number} had "
        "before the merge, so it stays where it is"
    )


def _add_stack_link_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "numbers",
        nargs="*",
        type=_review_number,
        metavar="NUMBER",
        help="one pull request to link to its parents, or a stack bottom first",
    )
    p.add_argument(
        "--base",
        action="store_true",
        help="print the base for a new pull request without linking anything",
    )
    p.add_argument("--json", action="store_true", help="the stack as data")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every forge command"
    )


def run_stack_link(args: argparse.Namespace) -> int:
    from . import stack_link, sync
    from .git import options

    if args.base == bool(args.numbers):
        raise _Stop("gw stack-link takes --base or pull request numbers", 2)
    if len(set(args.numbers)) != len(args.numbers):
        raise _Stop("gw stack-link names each pull request once", 2)
    if sync.offline():
        raise Refused(f"gw stack-link uses the forge, and {sync.OFFLINE} is set")
    options.verbose = args.verbose
    if args.base:
        base = stack_link.base()
        print(_json({"base": base}) if args.json else base)
        return 0
    result = stack_link.link(args.numbers)
    if args.json:
        print(_json(result))
    elif result["stack"] is None:
        print(f"#{args.numbers[0]} has no open parent")
    else:
        if result["created"]:
            done = "created"
        elif result["added"]:
            done = "added " + " ".join(f"#{n}" for n in result["added"])
        else:
            done = "already linked"
        members = " ".join(f"#{n}" for n in result["pull_requests"])
        print(f"stack {result['stack']}: {members} ({done})")
    return 0


# Failures first, so the row worth reading is the one at the top.
_BUCKETS = ("fail", "cancel", "blocked", "pending", "unknown", "skipping", "pass")
_BUCKET_INK = {
    "fail": RED,
    "cancel": RED,
    "blocked": YELLOW,
    "pending": YELLOW,
    "unknown": YELLOW,
    "skipping": DIM,
    "pass": GREEN,
}


def run_check_ci(args: argparse.Namespace) -> int:
    from . import ci, sync
    from .git import options

    if sync.offline():
        raise Refused(f"gw check ci reads the forge, and {sync.OFFLINE} is set")
    options.verbose = args.verbose

    def reader() -> dict:
        snapshot = ci.read(args.number)
        running = sum(c["bucket"] == "pending" for c in snapshot["checks"])
        progress.say(f"#{snapshot['pr']['number']}: {running} running")
        return snapshot

    try:
        with progress.running(not args.verbose):
            progress.say("reading checks")
            snapshot = ci.wait(reader) if args.wait else reader()
    except ci.Unreadable as exc:
        _refuse(str(exc))
        return 1

    if snapshot["stale"]:
        _warn("the review changed while it was read; run gw check ci again")
    elif args.wait and snapshot["checksState"] == "pending":
        _warn("checks are still running after 30 minutes")
    if args.json:
        print(_json(snapshot))
        return 0

    pr = snapshot["pr"]
    rows: list[Row] = [
        (Cell("STATE", BOLD), Cell("CHECK", BOLD), Cell("LINK", BOLD)),
        *(
            (
                Cell(c["bucket"], _BUCKET_INK.get(c["bucket"], "")),
                Cell(" / ".join(part for part in (c["workflow"], c["name"]) if part)),
                Cell(c["link"], DIM),
            )
            for c in sorted(
                snapshot["checks"],
                key=lambda c: (_BUCKETS.index(c["bucket"]), c["workflow"], c["name"]),
            )
        ),
    ]
    if snapshot["checks"]:
        print(table(rows))
    o = render.out
    print(
        f"{o(pr['url'], BOLD)}: {o(pr['headRef'], render.BRANCH)} at "
        f"{o(pr['headSha'][:7], YELLOW)}, checks {snapshot['checksState']}"
    )
    return 0


def _add_check_config_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", action="store_true", help="every check as data")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every forge command"
    )


def run_check_config(args: argparse.Namespace) -> int:
    from . import check_config
    from . import repo as R
    from .git import options

    options.verbose = args.verbose
    if not R.toplevel().value:
        raise Refused("gw check config checks a repository; run it inside one")
    checks = check_config.run(plugin_state())
    if args.json:
        print(_json({"checks": checks}))
    else:
        for check in checks:
            text = f"{check['name']}: {check['detail']}"
            if check["fix"]:
                text += f"\n{check['fix']}"
            if check["status"] == check_config.OK:
                _err(render.note(text))
            elif check["status"] == check_config.SKIPPED:
                _err(render.warn(text))
            else:
                _err(render.fail(text))
    return 0 if check_config.passed(checks) else 1


# --------------------------------------------------------------------------
# the four that land you somewhere
# --------------------------------------------------------------------------


def _add_cd_flags(p: argparse.ArgumentParser) -> None:
    """Shared by every command whose answer is a directory."""
    p.add_argument("--json", action="store_true", help="the result as data")
    p.set_defaults(quiet=False, verbose=False)
    p.add_argument(
        "--explain", action="store_true", help="print every git command and exit"
    )


def _add_cd_output_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("-q", "--quiet", action="store_true", help="the path alone")
    p.add_argument(
        "-v", "--verbose", action="store_true", help="print every git command"
    )


def _add_add_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("name", nargs="?", default="", metavar="NAME", help="the branch")
    p.add_argument(
        "base", nargs="?", default="", metavar="BASE", help="what to branch from"
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="start a branch only the remote has from its copy without asking",
    )
    _add_cd_flags(p)
    _add_cd_output_flags(p)


def _add_list_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "query", nargs="?", default="", metavar="QUERY", help="narrow the list"
    )
    p.add_argument("--table", action="store_true", help="print them all and pick none")
    # For the shell completions, which must not hold a candidate of their own.
    # Hidden because a person has --table, which is the same answer formatted
    # for eyes.
    p.add_argument("--complete", action="store_true", help=argparse.SUPPRESS)
    _add_cd_flags(p)


def _add_remove_flags(p: argparse.ArgumentParser) -> None:
    """gw prune's rules for one target. No --only: one target has one verdict."""
    p.add_argument(
        "query", nargs="?", default="", metavar="PATH|QUERY", help="which one"
    )
    p.add_argument(
        "--keep-branch",
        action="store_true",
        help="remove the checkout and retain its branch and stashes",
    )
    _add_assess_flags(p)
    p.add_argument(
        "--table",
        action="store_true",
        help="assess without prompting; uncoloured table",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="approve removal, including with --json or --table",
    )
    # Removal candidates omit main, which Git cannot remove.
    p.add_argument("--complete", action="store_true", help=argparse.SUPPRESS)


def _landed(args: argparse.Namespace, landed: wt_mod.Landed) -> int:
    """One destination on stdout, so `cd $(gw add x)` works."""

    if args.json:
        print(
            _json(
                {
                    "path": landed.path,
                    "branch": landed.branch,
                    "created": landed.created,
                },
                indent=2,
            )
        )
        return 0
    print(landed.path)
    return 0


def _approve_copy(args: argparse.Namespace) -> Callable[[str], bool] | None:
    """Who says yes to starting NAME from the remote's copy: --yes, a person
    at a terminal, or nobody, which `gw add` takes as a refusal."""
    if args.yes:
        return lambda copy: True
    if args.json or not sys.stdin.isatty():
        return None

    def ask(copy: str) -> bool:
        sys.stderr.write(
            render.ask(
                f"{args.name} exists only on the remote. Start it from {copy}?", "[y/N]"
            )
        )
        sys.stderr.flush()
        return sys.stdin.readline().strip().lower() in ("y", "yes")

    return ask


def run_add(args: argparse.Namespace) -> int:
    from . import new_branch
    from . import worktree as wt_mod
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()
    if not args.name:
        return _needs(args, "NAME")

    warn = None if args.quiet else _warn
    try:
        landed = wt_mod.add(
            args.name, args.base, warn=warn, approve=_approve_copy(args)
        )
    except new_branch.Refusal as exc:
        _refuse(str(exc))
        return 1
    if not args.quiet and not args.json:
        made = "on a new branch" if landed.created else "on the branch already here"
        _err(render.note(f"{render.branch(landed.branch)} {made}"))
    return _landed(args, landed)


def run_list(args: argparse.Namespace) -> int:
    """Pick a worktree to stand in, the main checkout included.

    The main checkout is where a finished branch leaves you, so leaving it out
    of the list is leaving out the only destination that is always there, and
    it is offered even from inside it. Any other worktree you are standing in
    is listed and never offered: picking it is the one answer that cannot take
    you anywhere.
    """

    from . import layout, pick, progress, states
    from . import repo as R
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()

    if args.complete:
        return _complete_worktrees(include_main=True)

    def every_state(rows: list[R.Worktree]) -> states.Reading:
        with progress.running():  # first, since it clears what threads said
            reading = states.Reading(rows)
            reading.wait()
        return reading

    here = R.toplevel().value
    rows = [w for w in R.worktrees() if "bare" not in w.flags]

    found = pick.matches(args.query, rows)

    if args.json:
        known = every_state(found).states
        listed = _worktree_rows(found, here)
        for entry in listed:
            entry.update(known[entry["path"]].data())
        print(_json(listed, indent=2))
        return 0

    if not found:
        _refuse("no worktree matches")
        return 1

    if args.table or not sys.stdin.isatty():
        # The picker's columns, without its numbers: `*` marks where you are.
        # Never coloured: like --json, it is what a script reads.
        reading = every_state(found)
        head: Row = ("", "WORKTREE", "BRANCH", "STATUS", "PATH")
        body: list[Row] = [
            (
                "*" if _same(w.path, here) else "",
                layout.name_of(w.path),
                w.label,
                reading.summary(w),
                w.path,
            )
            for w in found
        ]
        print(table([head, *body]))
        return 0

    # The main checkout is offered even to somebody standing in it: from a
    # subdirectory it is the way back to the top. Any other worktree you
    # stand in is shown above the rest, marked and never highlighted.
    def offerable(w: R.Worktree) -> bool:
        return w.main or not _same(w.path, here)

    offered = [w for w in found if offerable(w)]
    if not offered:
        _err(render.note(f"already in {render.branch(found[0].label)}"))
        return 0

    # Which repository this is, above the list, so nobody has to run
    # `git remote -v` to find out. Only where the picker is drawn: --table and
    # --json are what a script reads, and a query that narrows to one takes it
    # without showing anything.
    if not (args.query and len(offered) == 1):
        for name, url in R.remote_urls():
            _err(f"{render.ref(name)}: {url}")

    # The picker holds every worktree and opens filtered by the query, so one
    # esc widens it to all of them. A query that narrows to one has said
    # which. No query has not, even when the repository holds exactly one
    # other worktree.
    everyone = [w for w in rows if offerable(w)]
    status = None
    if not (args.query and len(offered) == 1):
        # A list that cannot be redrawn is printed once, so it waits.
        reading = states.Reading(rows) if pick.redraws() else every_state(rows)
        status = (reading.summary, reading.bell)
    chosen = pick.choose(
        everyone,
        outright=bool(args.query),
        shown=[("*", w) for w in rows if not offerable(w)],
        here=next((w for w in everyone if _same(w.path, here)), None),
        query=args.query or "",
        status=status,
    )
    return _land(chosen)


def run_select_main(args: argparse.Namespace) -> int:
    """Land in the worktree that has the head branch checked out.

    Taken from inside it too: from a subdirectory it is the way back to the
    top. The path is printed with or without a terminal, as `gw add` prints
    its own, so `cd "$(gw select-main)"` works in a script.
    """
    from . import pick
    from . import repo as R
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()

    branch = _require_head().branch
    found = [w for w in R.worktrees() if "bare" not in w.flags and w.branch == branch]
    if args.json:
        print(_json(_worktree_rows(found, R.toplevel().value), indent=2))
        return 0
    if not found:
        _err(
            render.fail(
                render.advise(
                    f"no worktree has {render.branch(branch)} checked out",
                    "To check it out, run:",
                    f"gw add {shlex.quote(branch)}",
                )
            )
        )
        return 1
    # Only a forced checkout puts one branch in two worktrees, and then the
    # picker asks which.
    return _land(pick.choose(found))


def _worktree_rows(found: list[R.Worktree], here: str) -> list[dict]:
    """The rows `--json` prints under `worktrees`."""
    return [
        {
            "branch": w.branch,
            "path": w.path,
            "main": w.main,
            "here": _same(w.path, here),
            "flags": sorted(w.flags),
        }
        for w in found
    ]


def _land(chosen: R.Worktree | None) -> int:
    """The picked worktree's path on stdout, for the gw function to enter."""
    if chosen is None:
        _err(render.note("nothing picked"))
        return 0
    print(chosen.path)
    return 0


def _remove_preview(args: argparse.Namespace, rows: list[verdicts.Verdict]) -> int:
    """The rows gw prune would print for these worktrees, and no removal.

    Never a bare path on stdout: the gw function changes into one.
    """
    if args.json:
        print(_json({"verdicts": _verdict_data(rows)}, indent=2))
        return 0
    if args.table:
        render.out.on = False
        render.plain = True
    print(_verdict_table(rows))
    if args.quiet:
        return 0
    print()
    print(_counted(rows))
    if len(rows) != 1:
        return 0
    sys.stdout.flush()
    if not rows[0].eligible:
        _note_ways_out(args, rows[0])
        return 0
    from . import prune

    # With the flags that made it eligible, or it removes nothing.
    flags = prune.delete_flags(args.permissions, args.keep_branch)
    command = " ".join(
        filter(None, ("gw remove", shlex.quote(rows[0].path), flags, "--yes"))
    )
    _err(render.note(render.advise("To remove it, run:", "", command)))
    return 0


def _note_ways_out(args: argparse.Namespace, row: verdicts.Verdict) -> None:
    """Every command that removes a worktree gw remove keeps, as typed.

    The --delete values it needs, as gw prune names them; --keep-branch,
    where only that waives the proof; and, for uncommitted changes, the git
    command that deletes the checkout with them. The guard refuses that one
    to gw, so it is printed for a person who has looked to run.
    """
    from . import prune
    from . import verdicts as V

    target = f"gw remove {shlex.quote(row.path)}"
    _note_needs(args, [row], target)
    if row.keep_needs is not None:
        flags = prune.delete_flags(row.keep_needs, keep_branch=True)
        _err(
            render.note(
                render.advise(
                    "To remove the worktree and retain the branch, run:",
                    "",
                    f"{target} {flags}",
                )
            )
        )
    if row.reason != V.UNCOMMITTED:
        return
    # It deletes the ignored paths and the HEAD reflog too, and says nothing.
    lost = []
    if row.ignored:
        lost.append(V.many(row.ignored, "ignored path"))
    if row.checkout_reflog:
        commits = V.many(len(row.checkout_reflog), "commit")
        lost.append(f"{commits} only its reflog holds")
    force = shlex.join(["git", "worktree", "remove", "--force", row.path])
    line = "To delete it anyway"
    if lost:
        line += ", with " + " and ".join(lost)
    if row.branch:
        line += f", and keep the branch {render.branch(row.branch)}"
    _err(render.note(render.advise(f"{line}, run:", "", force)))


def run_remove(args: argparse.Namespace) -> int:

    from . import layout, pick, prune
    from . import repo as R
    from . import worktree as wt_mod
    from .git import options

    options.verbose = args.verbose
    if args.explain:
        return _explain()

    if args.complete:
        return _complete_worktrees(include_main=False)

    # Assess cached evidence and protections before offering candidates.
    _require_head()
    rows, _, _, _, records = _assess(args, judge=wt_mod.removable, ask_forge=True)
    worktrees = [R.Worktree(v.path, "", v.branch, frozenset()) for v in rows]
    found = worktrees
    if args.query:
        found = [w for w in worktrees if _same(w.path, args.query)]
        if not found:
            found = [
                w for w in worktrees if args.query in (layout.name_of(w.path), w.branch)
            ]
    by_path = {v.path: v for v in rows}
    candidates = [by_path[w.path] for w in found if w.path in by_path]

    if not candidates:
        _refuse(
            "no worktree matches"
            if args.query
            else "no worktrees besides the main checkout"
        )
        return 1

    # gw prune's rule: without approval, a caller that cannot answer, or asked
    # for data, gets the assessment and nothing changes.
    if not args.yes and (args.json or args.table or not sys.stdin.isatty()):
        return _remove_preview(args, candidates)
    if args.query:
        _refuse_ambiguous(found)

    # The main checkout is listed and never offered: `git worktree remove`
    # refuses it whatever flag it is given. The worktree you stand in is
    # highlighted first, since it is the one you most likely came to remove.
    here = R.toplevel().value
    offered = [R.Worktree(v.path, "", v.branch, frozenset()) for v in candidates]
    picked = pick.choose(
        offered,
        shown=[("*" if _same(w.path, here) else "", w) for w in records if w.main],
        at=next((w for w in offered if _same(w.path, here)), None),
    )
    if picked is None:
        _err(render.note("nothing picked"))
        return 0
    chosen = by_path[picked.path]

    if not chosen.eligible:
        _refuse(
            prune.refusal(
                render.branch(chosen.label),
                chosen.facts,
                chosen.evidence if chosen.unproved else "",
            )
        )
        _note_ways_out(args, chosen)
        return 1

    prune.plan([chosen], _err, keep_branch=args.keep_branch)
    what = prune.deletions([chosen], keep_branch=args.keep_branch)
    if not args.yes and not prune.confirm(what, never=prune.never_synced([chosen])):
        _err(render.note("nothing removed"))
        return 0
    if _same(chosen.path, here):
        if not sys.stdin.isatty():
            raise Refused(
                f"not a terminal; removing current worktree {chosen.path} "
                "requires a second confirmation"
            )
        if not pick.yes(render.ask(f"remove current worktree {chosen.path}?", "[y/N]")):
            _err(render.note("nothing removed"))
            return 0
    outcome = wt_mod.remove(chosen, _err)
    if args.json:
        print(
            _json(
                {
                    "removed": chosen.label if outcome.worktree_removed else None,
                    "path": outcome.destination,
                    "outcome": vars(outcome),
                },
                indent=2,
            )
        )
    elif outcome.destination:
        print(outcome.destination)
    return int(bool(outcome.failed))


# --------------------------------------------------------------------------
# help
# --------------------------------------------------------------------------


# Exported by conf.d/worktrees.fish and worktrees.plugin.zsh, set to the
# release each came from. scripts/bump_version.py writes both.
PLUGIN_VERSION = "WORKTREES_PLUGIN_VERSION"


def _release(version: str) -> tuple[int, ...] | None:
    """`x.y.z` as numbers to compare, or None for anything else, such as the
    `0+unknown` of a source tree nothing installed."""
    parts = version.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def plugin_state() -> tuple[str, bool]:
    """What the shell plugin here says about its release, against this
    package's, and whether the two are the same release.

    A shell without the variable has no plugin loaded, or one from before the
    plugin carried it. Nothing here can tell those two apart.
    """
    plugin = os.environ.get(PLUGIN_VERSION, "")
    if not plugin:
        return (
            "No shell plugin here says which release it is: none is loaded,\n"
            "or it is older than the release that started saying so.",
            False,
        )
    if plugin == __version__:
        return (
            f"The shell plugin here is {plugin}, the same release as these commands.",
            True,
        )
    ours, theirs = _release(__version__), _release(plugin)
    if ours and theirs and theirs < ours:
        return (
            f"The shell plugin here is {plugin}, older than these commands.\n"
            "Run `fisher update` or `antidote update`, then open a new shell.\n"
            "If it is pinned to a tag, see https://github.com/MihaiBojin/worktrees#install",
            False,
        )
    if ours and theirs:
        return (
            f"The shell plugin here is {plugin}, newer than these commands.\n"
            "Upgrade them with `uv tool upgrade git-worktrees`.",
            False,
        )
    return (
        f"The shell plugin here is {plugin}, and these commands are {__version__}.",
        False,
    )


def run_version(args: argparse.Namespace) -> int:
    """The version of the installed distribution on stdout, which is what a
    script reads, and the shell plugin's on stderr."""
    from . import repo as R
    from . import sync

    print(__version__)
    text, same = plugin_state()
    _err(render.note(text) if same else render.warn(text))
    if R.toplevel().value:
        _err(render.note(sync.head_line(R.head())))
    return 0


def _guide() -> int:
    """Every gw command, with the shell plugin's shortcuts under each."""
    o = render.out
    print(
        f"{o('worktrees', BOLD)} {o(__version__, YELLOW)}: git worktree commands "
        "that refuse to lose work"
    )
    print()

    # The subcommand blue, what goes after it dim, a shortcut green, so each
    # kind of name reads as one thing. Plain text off a terminal.
    rows: list[Row] = [(Cell("COMMAND", BOLD), Cell("DOES", BOLD))]
    for path, c in command_rows():
        aliases = f" ({', '.join(c.aliases)})" if c.aliases else ""
        usage = f" {c.usage}" if c.usage else ""
        rows.append(
            (
                Cell.of(("gw ", DIM), (path, BLUE), (aliases, DIM), (usage, DIM)),
                Cell(c.about),
            )
        )
        for name, words in shortcuts(path, c):
            rows.append(
                (Cell.of(("  ", ""), (name, BOLD + GREEN)), Cell(" ".join(words), DIM))
            )
    print(table(rows))
    print()
    print("Indented names are shortcuts the shell plugin defines.")
    text, same = plugin_state()
    print(o(text, "" if same else YELLOW))
    return 0


def run_aliases(args: argparse.Namespace) -> int:
    """List the shortcuts both shell plugins ship, even outside a checkout."""
    groups = {
        "Worktrees": ("add", "list", "select-main"),
        "Branches": ("branch create", "branch status", "branch prune"),
        "Sync and push": ("sync", "fast-forward", "push"),
        "Cleanup": ("remove", "prune"),
        "PR queue": ("q scope", "q label", "q repos", "q run"),
        "Help": ("aliases",),
    }
    descriptions = {
        "gwr!": "remove without the usual prompt",
        "gwrk!": "remove the worktree and keep its branch",
        "gwp": "assess and prune worktrees",
        "gwp!": "prune eligible worktrees without asking",
        "gwpa": "allow all deletion categories",
        "gwpa!": "allow all categories and skip prompts",
        "gwqa": "queue a PR for merging",
        "gwqd": "exclude a PR from queue processing",
        "gwql": "list allowed repositories",
    }
    commands = dict(command_rows())
    sections = []
    for title, paths in groups.items():
        rows: list[Row] = []
        for path in paths:
            command = commands[path]
            for name, words in shortcuts(path, command):
                rows.append(
                    (
                        Cell("  " + name, BOLD + GREEN),
                        Cell(" ".join(words), DIM),
                        descriptions.get(name, command.about),
                    )
                )
        sections.append(render.out(title.upper(), BOLD + BLUE) + "\n" + table(rows))
    print("\n\n".join(sections))
    return 0


def shortcuts(path: str, command: _Command) -> list[tuple[str, list[str]]]:
    """Each shortcut the shell plugins define for this command, with the
    words it runs: `gwp!` runs `gw prune --yes`."""
    return [
        (name, ["gw", *path.split(), *flags.split()])
        for name, flags in command.shortcuts.items()
    ]


def _shortcuts_epilog(path: str, command: _Command) -> str | None:
    """The end of a command's --help, naming its shortcuts."""
    found = shortcuts(path, command)
    if not found:
        return None
    return (
        "Shell plugin shortcuts: "
        + "; ".join(f"{name} runs {' '.join(words)}" for name, words in found)
        + "."
    )


def _complete_commands() -> int:
    """Every subcommand and shorthand, for the shell completions.

    Name and description, tab-separated, which is what fish reads directly
    and what zsh splits for `_describe`. It comes from the same table `gw --help`
    prints, so a command added there needs no edit in either shell file.
    """
    for name, c in _COMMANDS.items():
        print(f"{name}\t{c.about}")
        for alias in c.aliases:
            print(f"{alias}\t{c.about}")
    return 0


def _complete_worktrees(include_main: bool) -> int:
    """The worktrees `gw list` or `gw remove` can reach, for the completions.

    No verdict and no fetch, so TAB stays fast: whether a branch is finished is
    what gw remove works out after you pick one, not what decides whether its
    name can be typed. `gw list` offers every one the protocol can carry, the
    current included, since the shell does the narrowing and a completion that
    hides a candidate is worse than one that offers a useless one.
    """
    from . import repo as R

    for w in R.worktrees():
        if "bare" in w.flags or (w.main and not include_main):
            continue
        if _offerable(w.path):
            print(f"{w.label}\t{w.path}")
    return 0


def _complete_group(group: str) -> int:
    for name, command in _GROUPS[group].items():
        print(f"{name}\t{command.about}")
    return 0


def _complete_branches() -> int:
    from .branch_cli import complete

    return complete()


def _fast_complete(words: list[str]) -> int | None:
    """Answer a shell completion before any parser is built, or None.

    Both shells ask one of a few fixed questions on every TAB, and building
    the argparse tree costs more than answering them: on Python 3.14 a parser
    imports `_colorize` as it is made. Only the exact words the completion
    files send land here, so anything else gets the full parser and its
    usage errors.
    """
    command = _CANONICAL.get(words[0]) if words else None
    rest = words[1:]
    answer: Callable[[], int]
    if command in ("list", "remove") and not rest:
        answer = functools.partial(_complete_worktrees, include_main=command == "list")
    elif command in _GROUPS and not rest:
        answer = functools.partial(_complete_group, command)
    elif command == "branch" and rest in (["status"], ["prune"]):
        answer = _complete_branches
    else:
        return None
    render.setup()
    try:
        return answer()
    except KeyboardInterrupt:
        _failed("", "interrupted")
        _err("")
        return 130
    except Refused as exc:
        _failed(str(exc), "refused")
        _err(render.fail(str(exc)))
        return 3
    except GitError as exc:
        _failed(str(exc), "git")
        _err(render.fail(str(exc)))
        return 1


# --------------------------------------------------------------------------
# the command table
# --------------------------------------------------------------------------


def _add_prune_flags(p: argparse.ArgumentParser) -> None:
    _add_assess_flags(p)
    add_status_flags(p)
    p.add_argument(
        "--table",
        action="store_true",
        help="assess without prompting; uncoloured table",
    )
    p.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="approve removal, including with --json or --table",
    )


def _add_branch_status_flags(p: argparse.ArgumentParser) -> None:
    from .branch_cli import status_flags

    status_flags(p)


def _add_branch_delete_flags(p: argparse.ArgumentParser) -> None:
    from .branch_cli import delete_flags

    delete_flags(p)


def _add_group_flags(group: str, p: argparse.ArgumentParser) -> None:
    p.add_argument("--complete", action="store_true", help=argparse.SUPPRESS)
    subs = p.add_subparsers(dest="subcommand")
    for name, command in _GROUPS[group].items():
        child = subs.add_parser(
            name,
            aliases=command.aliases,
            help=command.about,
            description=command.description,
            epilog=_shortcuts_epilog(f"{group} {name}", command),
        )
        child.set_defaults(subcommand=name)
        if command.flags:
            command.flags(child)


def run_branch_status(args: argparse.Namespace) -> int:
    from .branch_cli import status

    return status(args)


def run_branch_delete(args: argparse.Namespace) -> int:
    from .branch_cli import delete

    return delete(args)


def _run_group(group: str, args: argparse.Namespace) -> int:
    if args.subcommand:
        return _GROUPS[group][args.subcommand].run(args)
    if args.complete:
        return _complete_group(group)
    p = _parser(args.prog, _COMMANDS[group].description)
    _add_group_flags(group, p)
    p.print_help()
    return 0


run_branch = functools.partial(_run_group, "branch")
run_check = functools.partial(_run_group, "check")
run_q = functools.partial(_run_group, "q")


class _Command:
    """One command, every shorthand for it, and the shell plugin's shortcuts.

    Every alias reaches the row's function. Help prints these rows: `about`
    in the table `gw --help` prints, `description` at the top of the
    command's own --help.
    """

    __slots__ = (
        "about",
        "aliases",
        "description",
        "flags",
        "lands",
        "run",
        "shortcuts",
        "usage",
    )

    run: Callable[[argparse.Namespace], int]
    flags: Callable[[argparse.ArgumentParser], None] | None
    about: str
    description: str  # one or two sentences saying what the command does
    usage: str
    aliases: tuple[str, ...]
    # A shell function's name, and the flags it adds to `gw <command>`.
    shortcuts: dict[str, str]
    lands: bool  # changes the caller's directory, so the gw function cds

    def __init__(
        self,
        run: Callable[[argparse.Namespace], int],
        flags: Callable[[argparse.ArgumentParser], None] | None,
        about: str,
        description: str,
        usage: str = "",
        aliases: tuple[str, ...] = (),
        shortcuts: dict[str, str] | None = None,
        lands: bool = False,
    ) -> None:
        self.run = run
        self.flags = flags
        self.about = about
        self.description = description
        self.usage = usage
        self.aliases = aliases
        self.shortcuts = shortcuts or {}
        self.lands = lands


_BRANCH_COMMANDS: dict[str, _Command] = {
    "create": _Command(
        run_new_branch,
        _add_new_branch_flags,
        "branch off the head branch",
        "Branch NAME off the head ref with no upstream and check it out, or "
        "off this checkout with --here, without syncing. On a terminal on a "
        "branch other than the head branch, it asks whether to stack NAME "
        "there while the sync runs.",
        usage="NAME",
        shortcuts={"gwbc": ""},
    ),
    "status": _Command(
        run_branch_status,
        _add_branch_status_flags,
        "which branches are finished, and why",
        "Assess each local branch no worktree has checked out and say whether "
        "it is finished, with the proof. Name branches to assess only those.",
        usage="[NAME ...]",
        shortcuts={"gwbs": ""},
    ),
    "prune": _Command(
        run_branch_delete,
        _add_branch_delete_flags,
        "delete local branches proved finished",
        "Delete local branches proved finished, asking first unless --yes; "
        "--dry-run reports without deleting. Name the branches, pick them on a "
        "terminal, or pass --all for every one.",
        usage="[NAME ...]",
        shortcuts={"gwbp": ""},
    ),
}

_CHECK_COMMANDS: dict[str, _Command] = {
    "ci": _Command(
        run_check_ci,
        _add_check_ci_flags,
        "a pull request's checks, read from the forge",
        "Read one pull or merge request and its checks from GitHub or GitLab, "
        "without syncing first or changing anything. It exits 0 whenever it "
        "read a snapshot, failing checks included.",
        usage="[NUMBER]",
    ),
    "config": _Command(
        run_check_config,
        _add_check_config_flags,
        "gw's sign-in, GitHub and plugin settings",
        "Check that the forge's CLI is signed in, that GitHub squashes with "
        "each pull request's title and body, that your Claude Code and Codex "
        "settings enable the agent plugin, and that the shell "
        "plugin is this release. It changes nothing, never syncs first, and "
        "exits 1 when a check that ran is not ok.",
    ),
}

# The commands whose first word picks one of several.
_QUEUE_COMMANDS = {
    name: _Command(
        run_queue,
        functools.partial(_queue_flags, name),
        about,
        description,
        shortcuts=bindings,
        aliases=("merge",) if name == "run" else (),
    )
    for name, about, description, bindings in (
        (
            "scope",
            "show open reviews and queue labels",
            "List open reviews in allowed repositories or find your own.",
            {"gwq": ""},
        ),
        (
            "repos",
            "manage the worker's allowed repositories",
            "Allow a repository for this account, revoke it or list targets.",
            {"gwql": "list"},
        ),
        (
            "label",
            "mark one or more reviews for processing",
            "Add queue labels to named reviews or all open reviews in this repository.",
            {"gwqa": "--queued", "gwqd": "--donotqueue"},
        ),
        (
            "run",
            "process the queue and merge ready PRs",
            "Process queued reviews, oldest eligible review first. "
            "Finish the pass and exit 1 if repairs are needed.",
            {"gwqrun": ""},
        ),
    )
}
_GROUPS = {"branch": _BRANCH_COMMANDS, "check": _CHECK_COMMANDS, "q": _QUEUE_COMMANDS}


_COMMANDS: dict[str, _Command] = {
    "aliases": _Command(
        run_aliases,
        None,
        "list shell shortcuts by group",
        "Show the shortcuts the fish and zsh plugins define and what each runs.",
        shortcuts={"gwh": ""},
    ),
    "sync": _Command(
        run_sync,
        _add_sync_flags,
        "refresh remote refs and forge evidence",
        "Fetch every remote and its tags, and record which local branch tips "
        "the forge has merged. Every other command runs it first once the last "
        "sync is WORKTREES_SYNC_TTL seconds old, 300 by default.",
        shortcuts={"gws": ""},
    ),
    "branch": _Command(
        run_branch,
        functools.partial(_add_group_flags, "branch"),
        "create, assess and delete local branches",
        "Start a branch off the head ref, or assess and delete local branches "
        "no worktree has checked out.",
    ),
    "prune": _Command(
        run_prune,
        _add_prune_flags,
        "assess worktrees and remove eligible ones",
        "Assess every worktree, and on a terminal ask before removing the "
        "eligible ones. Nonterminal input, --json, --table and --only assess "
        "without removing; --yes approves removal and cannot be combined with "
        "--only.",
        aliases=("p",),
        shortcuts={
            "gwp": "",
            "gwp!": "--yes",
            "gwpa": "--delete all",
            "gwpa!": "--delete all --yes",
        },
    ),
    "add": _Command(
        run_add,
        _add_add_flags,
        "create a worktree and land you in it",
        "Create a worktree for branch NAME and change into it, checking out the "
        "branch if it exists, or its remote copy after asking or with --yes. A "
        "new branch starts from BASE, or from the head ref without one.",
        usage="NAME [BASE]",
        aliases=("a",),
        shortcuts={"gwa": ""},
        lands=True,
    ),
    "list": _Command(
        run_list,
        _add_list_flags,
        "list worktrees or pick a destination",
        "Pick a worktree on a terminal and change into it; QUERY narrows the "
        "list, and takes the one worktree it matches outright. Without a "
        "terminal, or with --json or --table, print the matching worktrees.",
        usage="[QUERY]",
        aliases=("l",),
        shortcuts={"gwl": ""},
        lands=True,
    ),
    "select-main": _Command(
        run_select_main,
        _add_cd_flags,
        "change into the worktree on the head branch",
        "Change into the worktree that has the head branch checked out, from "
        "anywhere, the one you stand in included. Without a terminal it prints "
        "the path, and with --json the worktree's row.",
        aliases=("main", "m"),
        shortcuts={"gwm": ""},
        lands=True,
    ),
    "remove": _Command(
        run_remove,
        _add_remove_flags,
        "remove a worktree",
        "Remove one worktree and its branch once the branch is proved finished; "
        "a terminal picks and asks, and --keep-branch keeps the branch. "
        "Nonterminal input, --json and --table assess the match without "
        "removing; --yes approves removal, except of the worktree you stand in, "
        "which needs a second answer at a terminal.",
        usage="[QUERY]",
        aliases=("rm",),
        shortcuts={"gwr": "", "gwr!": "--yes", "gwrk!": "--keep-branch --yes"},
        lands=True,
    ),
    "fast-forward": _Command(
        run_fast_forward,
        _add_fast_forward_flags,
        "bring this branch level with the head ref",
        "Bring the branch you stand on level with the head ref: fast-forward "
        "it, or rebase its own commits and stop at the first conflict, after a "
        "fetch and a forge query it refuses to go without unless "
        "WORKTREES_OFFLINE is set. A branch merged there keeps its name, and "
        "the checkout moves to a new branch from the head ref or --from, "
        "carrying the commits made after the merge.",
        usage="[NAME]",
        aliases=("ff",),
        shortcuts={"gwff": ""},
    ),
    "update": _Command(
        run_update,
        _add_update_flags,
        "merge the fetched review target",
        "Merge the review target into a clean branch and preserve its commits.",
    ),
    "push": _Command(
        run_push,
        _add_push_flags,
        "push a branch or tag to the default remote",
        "Fetch and push this branch with checks for remote work and merged "
        "commits, or use --tag NAME to publish one existing local tag. "
        "Tag publication preserves existing remote tags.",
        shortcuts={"gwpu": ""},
    ),
    "check": _Command(
        run_check,
        functools.partial(_add_group_flags, "check"),
        "read a pull request's CI, or gw's own configuration",
        "Read the CI checks of a pull request, or whether gw and its agent "
        "plugin are configured. Neither changes anything.",
    ),
    "ci-retry": _Command(
        run_ci_retry,
        _add_ci_retry_flags,
        "rerun GitHub jobs that got no runner",
        "Read the GitHub Actions runs of one pull request, or of one workflow "
        "on a commit, and rerun the jobs GitHub cancelled because no runner "
        "picked them up, 15 minutes to 4 hours apart, for up to 24 hours. Any "
        "other failure is reported and never rerun.",
        usage="[NUMBER]",
    ),
    "q": _Command(
        run_q,
        functools.partial(_add_group_flags, "q"),
        "manage the pull request queue",
        "Manage queued reviews on GitHub and GitLab.",
    ),
    "merge-ready": _Command(
        run_merge_ready,
        _add_merge_ready_flags,
        "retry CI and merge passing GitHub PRs",
        "Merge GitHub pull requests with passing checks independently. "
        "Use --all for open reviews and --watch to include future reviews.",
        usage="NUMBER... | --all",
    ),
    "merge": _Command(
        run_merge,
        _add_merge_flags,
        "squash checked GitHub PRs or a GitLab MR",
        "Squash one GitLab MR or the named GitHub PRs after checking each head "
        "and its CI, including open parents in a native stack. "
        "Use --json for the outcome of the merge attempt.",
        usage="NUMBER...",
    ),
    "stack-link": _Command(
        run_stack_link,
        _add_stack_link_flags,
        "link open GitHub PRs into a native stack",
        "Link a GitHub pull request to its open parents, or name the stack "
        "bottom first. Use --base to find the parent before opening a pull request.",
        usage="NUMBER... | --base",
    ),
    "version": _Command(
        run_version,
        None,
        "the version this package installs",
        "Print this package's version on stdout, and on stderr whether the "
        "shell plugin is the same release.",
        aliases=("v",),
    ),
}


def command_rows() -> list[tuple[str, _Command]]:
    """Every executable command with its full subcommand path."""
    return [
        (name, command) for name, command in _COMMANDS.items() if name not in _GROUPS
    ] + [
        (f"{group} {name}", command)
        for group, commands in _GROUPS.items()
        for name, command in commands.items()
    ]


def _canonical() -> dict[str, str]:
    """Every name and shorthand, mapped to the command it runs.

    A collision is a typo in the table above, and import is the cheapest
    moment to hear about it: a dict comprehension would keep the last one and
    leave a command reachable under a name that runs a different one.
    """
    found: dict[str, str] = {}
    for name, command in _COMMANDS.items():
        for alias in (name, *command.aliases):
            if alias in found:
                raise AssertionError(f"{alias} names both {found[alias]} and {name}")
            found[alias] = name
    return found


_CANONICAL = _canonical()


# --------------------------------------------------------------------------
# entry points
# --------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    """argparse, with its help on a stream the caller can see.

    A command that changes directory prints its destination on stdout, and
    the gw shell function captures that stream, so its help goes to stderr.
    The rest keep argparse's stdout, where `gw prune -h | less` reads it.
    """

    def __init__(self, *args, lands: bool = False, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.lands = lands
        # Subparsers are built from this class too and their defaults win, so
        # every command finds the parser that names it, for `_needs`.
        self.set_defaults(parser=self)

    def print_help(self, file=None) -> None:
        if file is None:
            file = sys.stderr if self.lands else sys.stdout
        # argparse decides colour by asking whether sys.stdout is a terminal,
        # whatever stream the help goes to, so it is asked about this one.
        saved, sys.stdout = sys.stdout, file
        try:
            text = self.format_help()
        finally:
            sys.stdout = saved
        file.write(text)


def _parser(prog: str, description: str) -> argparse.ArgumentParser:
    return _Parser(prog=prog, description=description)


def _needs(args: argparse.Namespace, what: str) -> int:
    """A missing argument: say which, then the help that explains it.

    Both on stderr, since a shell function prints nothing it captured from a
    command that failed.
    """
    _refuse(f"{args.prog} needs {what}", "usage")
    _err("")
    args.parser.print_help(sys.stderr)
    return 2


def gw(argv: list[str] | None = None) -> int:
    """The short name. Its own prog, so a usage error names what was typed."""
    return main(argv, prog="gw")


def main(argv: list[str] | None = None, prog: str = "worktrees") -> int:
    """The CLI a shim and an agent call."""
    args_in = sys.argv[1:] if argv is None else argv
    if args_in and args_in[0] == "--complete":
        return _complete_commands()
    if args_in and args_in[-1] == "--complete":
        answered = _fast_complete(args_in[:-1])
        if answered is not None:
            return answered
    if args_in in ([], ["-h"], ["--help"]):
        render.setup()
        return _guide()
    if args_in == ["--explain"]:
        render.setup()
        return _explain()
    from . import audit

    render.setup()
    audit.arrive()
    code: int | None = None
    try:
        code = _command(args_in, prog)
        return code
    except SystemExit as exc:
        # argparse leaves this way: 0 after --help, which is not recorded,
        # and 2 for a usage error, which left before recording began.
        code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
        if code and not audit.begun():
            # Nothing began, so argparse refused the words themselves.
            _audited(prog, args_in, strict=False)
            audit.failed("", "usage")
        raise
    finally:
        audit.end(code)


def _audited(prog: str, words: list[str], *, strict: bool = True) -> bool:
    """Start the audit log for a command that is going to run or be refused.

    After the words are parsed, so `gw prune --help` and `gw prune --explain`
    record nothing and print even when `WORKTREES_AUDIT` holds a value it
    does not take. False when it does and `strict` asks to hear of it; a
    usage error is already the answer, and says nothing more.
    """
    from . import audit

    try:
        audit.begin(prog, words)
    except audit.Invalid as exc:
        if strict:
            _err(render.fail(str(exc)))
            return False
    return True


def _command(args_in: list[str], prog: str) -> int:
    """Run one command; the audit log records what happens in here."""
    if args_in[0] not in _CANONICAL:
        # A worktree is reached through `gw list`, so no name competes with a
        # command or a shorthand.
        render.setup()
        word = shlex.quote(args_in[0])
        message = (
            f"{prog}: {word} is not a command\n"
            f"Run: gw list {word} to pick a worktree, or gw --help"
        )
        _err(render.fail(message))
        _audited(prog, args_in, strict=False)
        _failed(message, "usage")
        return 2

    p = _parser(prog, "Git worktree commands that refuse to lose work.")
    subs = p.add_subparsers(dest="command")
    name = _CANONICAL[args_in[0]]
    command = _COMMANDS[name]
    sub = subs.add_parser(
        name,
        aliases=list(command.aliases),
        help=command.about,
        description=command.description,
        epilog=_shortcuts_epilog(name, command),
        lands=command.lands,
    )
    if command.flags:
        command.flags(sub)
    return _dispatch(p, args_in)


def _dispatch(p: argparse.ArgumentParser, argv: list[str]) -> int:
    render.setup()
    args = p.parse_args(argv)
    # The parsed flags, not the raw words: `--complete` after `--` is a query.
    meta = getattr(args, "explain", False) or getattr(args, "complete", False)
    if not meta and not _audited(p.prog, argv):
        return 2
    # argparse gives a subparser its own prog; rebuild it rather than reach
    # into the private table for it. The alias the caller typed, not the
    # canonical name, so a usage line echoes what they wrote.
    args.prog = f"{p.prog} {args.command}"
    # The command as typed, for a refusal that ends with the same run offline.
    args.typed = shlex.join([p.prog, *argv])
    if getattr(args, "subcommand", None):
        args.prog += f" {args.subcommand}"
    run = _COMMANDS[_CANONICAL[args.command]].run
    try:
        if getattr(args, "quiet", False) and getattr(args, "verbose", False):
            raise _Stop("--quiet and --verbose cannot be combined", 2)
        values = getattr(args, "delete", [])
        if getattr(args, "keep_branch", False) and set(values) - {
            "reflog",
            "stale-lock",
        }:
            raise _Stop(
                "--keep-branch takes only --delete reflog and --delete stale-lock", 2
            )
        args.permissions = frozenset(values)
        if "all" in values:
            # Only here: verdicts pulls in the assessment, which costs every
            # command that does not assess a tenth of its startup.
            from .verdicts import PERMISSIONS

            args.permissions = PERMISSIONS
        if run is run_push and args.to is not None and args.tag is not None:
            raise _Stop("--to cannot be combined with --tag", 2)
        if run is run_prune and args.only and args.yes:
            raise _Stop("--only cannot be combined with --yes", 2)
        # Forge commands read live evidence and do not sync local refs first.
        live = (
            run_check,
            run_ci_retry,
            run_merge_ready,
            run_merge,
            run_stack_link,
            run_q,
        )
        if (
            run not in (run_version, run_aliases, run_sync, *live)
            and not getattr(args, "explain", False)
            and not getattr(args, "complete", False)
            and not (hasattr(args, "name") and not args.name)
            and not (run is run_branch and not getattr(args, "subcommand", None))
        ):
            from . import repo as R
            from .git import options

            options.verbose = getattr(args, "verbose", False)
            R.require_offline_git()
            # list reads only the worktree records, which no fetch changes, so
            # it neither syncs first nor says how fresh the evidence is. branch
            # create syncs itself, since it asks its question during the sync.
            creates = run is run_branch and args.subcommand == "create"
            # push fetches the default remote itself, whatever the TTL.
            first = run not in (run_list, run_push, run_update) and not creates
            if first and R.toplevel().value:
                if run is run_fast_forward:
                    # A rebase stopped here continues whatever the network says.
                    if not args.resume:
                        _fetch_due(args)
                else:
                    _refresh(args)
                _notices(args)
        code = run(args)
        merged = sys.modules.get("worktrees.merged")
        quiet = getattr(args, "quiet", False) or getattr(args, "json", False)
        if merged is not None and merged.lacking.is_set() and not quiet:
            _err(
                render.warn(
                    "some verdicts are unknown: "
                    f"{merged.LACKING}, and assessment fetches none\n"
                    "git backfill fetches them"
                )
            )
        return code
    except KeyboardInterrupt:
        _failed("", "interrupted")
        _err("")
        return 130
    except _Stop as exc:
        _failed(str(exc), "usage" if exc.code == 2 else "refused")
        _err(render.fail(str(exc)))
        return exc.code
    except Refused as exc:
        _failed(str(exc), "refused")
        _err(render.fail(str(exc)))
        return 3
    except GitError as exc:
        _failed(str(exc), "git")
        _err(render.fail(str(exc)))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
