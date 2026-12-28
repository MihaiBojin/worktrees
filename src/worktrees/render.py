"""Turning data into the text a terminal shows.

Colour where something will render it, and columns that line up.

Colour is off until `setup()` decides, per stream. stdout carries the data
`cd $(gw add x)` and `jq` read, so a redirect, a pipe, a non-empty `NO_COLOR` or
`TERM=dumb` all mean the bytes go out exactly as they would have without this
module.

Non-empty is the no-color.org rule, and the reason `supported` tests the value
rather than the key: `NO_COLOR=` unsets the request instead of making it.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
import textwrap
import unicodedata
from collections.abc import Sequence
from typing import IO

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
REVERSE = "\033[7m"
RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
BLUE = "\033[34m"
MAGENTA = "\033[35m"
CYAN = "\033[36m"


def supported(stream: IO[str]) -> bool:
    """Would colour on this stream reach something that renders it?"""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("TERM", "") == "dumb":
        return False
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


class Ink:
    """Wrap text in a code, or hand it back untouched when colour is off."""

    def __init__(self, on: bool = False) -> None:
        self.on = on

    def __call__(self, text: str, code: str) -> str:
        return f"{code}{text}{RESET}" if self.on and code and text else text


out = Ink()
err = Ink()


def setup() -> None:
    """Decide once, per stream, before anything prints."""
    out.on = supported(sys.stdout)
    err.on = supported(sys.stderr)


class Cell:
    """One cell. The width comes from the text, the code paints it after.

    `Cell.of` builds one from pieces, each painted its own way, for a cell
    such as `gw add NAME [BASE]` whose command and arguments differ.
    """

    __slots__ = ("code", "parts", "text")

    text: str
    code: str
    parts: tuple[tuple[str, str], ...]

    def __init__(self, text: str, code: str = "") -> None:
        self.text = text
        self.code = code
        self.parts = ()

    @classmethod
    def of(cls, *parts: tuple[str, str]) -> Cell:
        cell = cls("".join(text for text, _ in parts))
        cell.parts = parts
        return cell

    def painted(self, width: int, ink: Ink | None = None) -> str:
        ink = ink or out
        if not self.parts:
            return ink(self.text.ljust(width), self.code)
        pad = " " * (width - len(self.text))
        return "".join(ink(text, code) for text, code in self.parts) + pad


Row = tuple["str | Cell", ...]


def table(rows: list[Row], ink: Ink | None = None) -> str:
    """Columns wide enough for their content, the last one unpadded.

    Painted for stdout unless `ink` is `err`, for a table bound for stderr.

    Padding runs on the text and painting after it. The other order counts an
    escape sequence as width, and every column under a coloured cell sits
    crooked by exactly the length of the code.

    A cell holding a newline makes its row that many lines tall, the other
    cells blank below their first line, and each line is painted on its own
    so no code spans a newline.
    """
    if not rows:
        return ""
    grid = [
        [_lines(c if isinstance(c, Cell) else Cell(c)) for c in row] for row in rows
    ]
    widths = [
        max(len(line.text) for row in grid for line in row[i])
        for i in range(len(grid[0]))
    ]
    blank = Cell("")
    lines = []
    for row in grid:
        for k in range(max(map(len, row))):
            cells = [c[k] if k < len(c) else blank for c in row]
            padded = [c.painted(widths[i], ink) for i, c in enumerate(cells[:-1])]
            lines.append("  ".join([*padded, cells[-1].painted(0, ink)]).rstrip())
    return "\n".join(lines)


# Set by --table, which is what a script reads: no wrapping and no box
# characters, on a terminal too.
plain = False


def _cell(ch: str) -> int:
    """The terminal columns one character takes: two for a wide one, none
    for a combining mark."""
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def width(text: str) -> int:
    """The terminal columns `text` takes, which `len` counts wrong for CJK."""
    return sum(_cell(ch) for ch in text)


def fit(text: str, room: int) -> str:
    """The longest start of `text` that takes at most `room` columns, so a
    line cut to the terminal's width never wraps."""
    used = 0
    for i, ch in enumerate(text):
        used += _cell(ch)
        if used > room:
            return text[:i]
    return text


def columns(stream: IO[str]) -> int | None:
    """The width a terminal gives this stream, or None when it is not one.

    Nothing wraps off a terminal: a pipe or a file gets each line whole.
    """
    if plain:
        return None
    try:
        if not stream.isatty():
            return None
    except (AttributeError, ValueError):
        return None
    return shutil.get_terminal_size().columns


def ruled(stream: IO[str]) -> bool:
    """Would box-drawing characters on this stream reach something that draws
    them? A terminal that takes UTF-8; anything else gets `+`, `-` and `|`."""
    if plain or os.environ.get("TERM", "") == "dumb":
        return False
    try:
        return (
            stream.isatty() and "utf" in (getattr(stream, "encoding", "") or "").lower()
        )
    except (AttributeError, ValueError):
        return False


# Corners and joints row by row, then the two strokes.
_RULES = {True: "┌┬┐├┼┤└┴┘─│", False: "+++++++++-|"}
# A reason shorter than this is not worth wrapping to.
_NARROWEST = 24

Record = tuple[Row, Sequence["str | Cell"]]


def records(
    head: Row,
    rows: Sequence[Record],
    width: int | None = None,
    lines: bool = False,
    ink: Ink | None = None,
) -> str:
    """A box of records: each a line of short cells under `head`, then its
    details across the full width of the box.

    A detail that is a string is prose and wraps to `width`, the terminal's;
    one that is a Cell is a command or a path and is never broken, so it
    pastes back whole. With no `width` nothing wraps. The last column
    stretches so both kinds of line end at the same edge. `lines` draws with
    box characters, and without it with `+`, `-` and `|`.
    """
    ink = ink or out
    tl, tm, tr, ml, mm, mr, bl, bm, br, dash, bar = tuple(_RULES[lines])
    grid = [[c if isinstance(c, Cell) else Cell(c) for c in row] for row in [head]]
    grid += [[c if isinstance(c, Cell) else Cell(c) for c in row] for row, _ in rows]
    widths = [max(len(row[i].text) for row in grid) for i in range(len(head))]
    natural = sum(widths) + 3 * (len(widths) - 1)

    details = [d for _, found in rows for d in found]
    # What cannot be broken sets the least the box can be: a whole Cell, or
    # the longest word of a line of prose.
    fixed = max(
        [natural]
        + [len(d.text) for d in details if isinstance(d, Cell)]
        + [len(w) + 2 for d in details if isinstance(d, str) for w in d.split()]
    )
    prose = max([len(d) for d in details if isinstance(d, str)], default=0)
    limit = None if width is None else max(width - 4, _NARROWEST)
    inner = max(fixed, prose if limit is None else min(prose, limit))
    widths[-1] += inner - natural

    def rule(left: str, joint: str, right: str) -> str:
        return ink(left + joint.join(dash * (w + 2) for w in widths) + right, DIM)

    edge = ink(bar, DIM)

    def short(cells: list[Cell]) -> str:
        painted = [c.painted(widths[i], ink) for i, c in enumerate(cells)]
        return f"{edge} " + f" {edge} ".join(painted) + f" {edge}"

    def wide(cell: Cell) -> str:
        return f"{edge} {cell.painted(inner, ink)} {edge}"

    result = [rule(tl, tm, tr), short(grid[0])]
    open_below = True  # whether the line above ends in column joints
    for cells, (_, found) in zip(grid[1:], rows, strict=True):
        result.append(rule(ml, mm if open_below else tm, mr))
        result.append(short(cells))
        open_below = True
        wrapped: list[Cell] = []
        for detail in found:
            if isinstance(detail, Cell):
                wrapped.append(detail)
                continue
            wrapped += [
                Cell(line)
                for line in textwrap.wrap(
                    detail,
                    inner,
                    subsequent_indent="  ",
                    break_long_words=False,
                    break_on_hyphens=False,
                )
            ]
        if wrapped:
            result.append(rule(ml, bm, mr))
            result += [wide(cell) for cell in wrapped]
            open_below = False
    result.append(rule(bl, bm if open_below else dash, br))
    return "\n".join(result)


def _lines(cell: Cell) -> list[Cell]:
    """A cell, one per line of its text, each painted as the cell is."""
    if "\n" not in cell.text:
        return [cell]
    return [Cell(line, cell.code) for line in cell.text.split("\n")]


# --------------------------------------------------------------------------
# messages on stderr
# --------------------------------------------------------------------------


# What each verdict prints in, in `gw prune` and `gw branch status` alike, and in the
# counts under them. A branch is the same bold magenta it is on stderr.
VERDICT = {"remove": GREEN, "keep": BLUE}
BRANCH = BOLD + MAGENTA
VERDICTS = tuple(VERDICT)


def counted(verdicts: list[str]) -> str:
    """Count each verdict with its own name and colour."""
    return ", ".join(f"{out(str(verdicts.count(v)), VERDICT[v])} {v}" for v in VERDICTS)


def branch(name: str) -> str:
    """A local branch, in a message bound for stderr."""
    return err(name, BRANCH)


def ref(name: str) -> str:
    """A remote, or a ref a branch is measured against: origin/main."""
    return err(name, BLUE)


def command(text: str) -> str:
    """A command line quoted in a message: bold, as one piece, in whatever
    colour the line around it has."""
    return err(text, BOLD)


def advise(said: str, advice: str, *commands: str) -> str:
    """A message in parts: what happened, then what to do about it, then each
    command alone on its line, cyan and indented, to be read apart and pasted.
    """
    listed = "\n".join(f"    {err(c, BOLD + CYAN)}" for c in commands)
    return "\n\n".join(filter(None, (said, advice, listed)))


def restore(name: str, sha: str) -> str:
    """`git branch NAME SHA`, the line that puts a branch back: quoted to
    paste, and painted the way a table paints a branch and a sha."""
    return f"{command('git branch')} {branch(shlex.quote(name))} {err(sha, YELLOW)}"


_ESCAPES = {
    "\a": "\\a",
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\v": "\\v",
    "\f": "\\f",
    "\r": "\\r",
    '"': '\\"',
    "\\": "\\\\",
}


def printable(text: str) -> str:
    """A path as `git status` quotes it, when a character in it would not print.

    A newline splits the line the path is on and an escape reaches the
    terminal as a code, so such a path goes in double quotes with each of
    those characters escaped, and every other byte that would not print in
    octal.
    """
    if text.isprintable():
        return text
    return '"' + "".join(_escape(c) for c in text) + '"'


def _escape(c: str) -> str:
    if c in _ESCAPES:
        return _ESCAPES[c]
    if c.isprintable():
        return c
    return "".join(f"\\{b:03o}" for b in c.encode("utf-8", "surrogateescape"))


def ask(question: str, hint: str) -> str:
    """A prompt on stderr: the question bold, the answers it takes dim."""
    return f"{err(question, BOLD)} {err(hint, DIM)} "


# Text `branch`, `ref` or `command` already painted, left as it is; then a
# quoted command, a path, a flag, or a sha with at least one digit, so a word
# like `deadbeef` in prose stays prose. Quoted before flag: a flag inside one
# stays part of the command it belongs to. A path is a word that starts with
# `/`, `~/`, `./` or `../`, dim as in a table, and taken whole before the flag
# and sha passes, which would otherwise find both inside it. Commands and flags
# are bold rather than a colour, so they read as part of the line they sit
# in: red in a failure.
_TOKEN = re.compile(
    r"(?P<painted>\033\[[\d;]*m.*?\033\[0m)"
    r"|(?P<quoted>'[^'\n]+')"
    r"|(?P<path>(?<![^\s(])(?:~|\.{1,2})?/[^\s'\"),;:]*)"
    r"|(?P<flag>(?<![\w-])--?[A-Za-z][\w-]*)"
    r"|(?P<sha>\b(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b)"
)
_TOKEN_CODE = {"quoted": BOLD, "path": DIM, "flag": BOLD, "sha": YELLOW}


def _tokens(text: str) -> str:
    def paint(m: re.Match[str]) -> str:
        if m.lastgroup == "painted":
            return m.group()
        return err(m.group(), _TOKEN_CODE[m.lastgroup or ""])

    return _TOKEN.sub(paint, text)


def _message(
    symbol: str, code: str, text: str, base: str = "", detail: str = DIM
) -> str:
    """The symbol, the first line as the headline in `base`, any further
    lines in `detail`.

    A painted name ends with a reset, so `base` is put back after each one in
    the headline and `detail` after each one in a further line; without that,
    the words after a branch name lose the line's colour.

    Plain text when stderr is not a terminal: the symbol is decoration, and a
    log or a pipe gets the words as they were.
    """
    if not err.on:
        return text
    head, *rest = text.split("\n")
    head = _tokens(head)
    if base:
        head = base + head.replace(RESET, RESET + base) + RESET
    lines = [f"{err(symbol, BOLD + code)} {head}"]
    lines += [
        f"    {err(line.replace(RESET, RESET + detail), detail)}" if line else ""
        for line in rest
    ]
    return "\n".join(lines)


def fail(text: str) -> str:
    """Why nothing was done. The first line is red: it is the error. What
    follows is what to do about it, in the terminal's own colour."""
    return _message("✗", RED, text, base=RED, detail="")


def warn(text: str) -> str:
    """Something done differently from how it was asked, or might be stale."""
    return _message("⚠", YELLOW, text)


def note(text: str) -> str:
    """What the command is doing on the caller's behalf."""
    return _message("→", CYAN, text)


# Enough of `git worktree list` or a forge answer to see its shape.
_TRACE_LINES = 20


def trace(
    argv: Sequence[str], code: int, stdout: str, stderr: str, failed: bool
) -> str:
    """One command for -v: the line that pastes back, what it printed, its
    exit code, and a blank line before the next.

    The exit code is shown when it is not 0 or when nothing was printed,
    since for `show-ref --quiet` and its kind the code is the whole answer.
    """
    # NUL-separated output (`-z`) reads one record to a line.
    printed = [ln for ln in stdout.replace("\0", "\n").splitlines() if ln]
    errors = [ln for ln in stderr.splitlines() if ln]
    lines = [f"{err('+', DIM)} {err(shlex.join(argv), BOLD)}"]
    shown = printed[:_TRACE_LINES]
    lines += [f"  {err(ln, DIM)}" for ln in shown]
    if len(printed) > len(shown):
        lines.append(f"  {err(f'... {len(printed) - len(shown)} more', DIM)}")
    lines += [f"  {err(ln, RED if failed else DIM)}" for ln in errors]
    if code or not (printed or errors):
        lines.append(f"  {err(f'exit {code}', RED if failed else DIM)}")
    return "\n".join(lines) + "\n"
