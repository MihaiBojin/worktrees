"""The conventions a repository excepts in `.releasetools.yaml`.

https://github.com/releasetools/conventions/blob/main/FORMAT.md defines the
file. This reads one list from it, `conventions.except`, in the YAML subset
the format allows, and raises on a spelling of that list it does not read.
"""

from __future__ import annotations

import os
import re

from .errors import Refused
from .git import git

CONFIG_FILE = ".releasetools.yaml"


# Exit 128 is a commit without the file, which excepts nothing.
@git(f"show $commit:{CONFIG_FILE}", ok=(0, 128))
def config_at(commit: str) -> None:
    """The file as one commit holds it."""


def excepts(
    convention: str, commit: str, repo: str | os.PathLike[str] | None = None
) -> bool:
    """Whether the file at `commit` lists `convention` under conventions.except."""
    found = config_at(commit, repo=repo)
    return bool(found) and convention in exceptions(found.out)


def exceptions(text: str) -> list[str]:
    """The names under the top-level `conventions.except`."""
    names: list[str] = []
    inside = listing = False
    keys = 0  # the indent of the keys under `conventions`, once one is read
    for number, raw in enumerate(text.splitlines(), 1):
        line = _uncommented(raw).rstrip()
        word = line.lstrip(" ")
        if not word or word in ("---", "..."):
            continue
        if word.startswith("\t"):
            raise _unread(number, "YAML indents with spaces")
        indent = len(line) - len(word)
        key, colon, value = word.partition(":")
        key, value = _unquoted(key.strip()), value.strip()
        if indent == 0:
            inside, listing, keys = key == "conventions" and bool(colon), False, 0
            if inside:
                names = []
                if value:
                    raise _unread(number, "conventions takes its keys on lines below")
            continue
        if not inside:
            continue
        keys = keys or indent
        if indent > keys:
            if not listing:
                continue
            if not word.startswith("- "):
                raise _unread(number, "expected '- NAME' under except")
            names.append(_unquoted(word[2:].strip()))
            continue
        if indent < keys or not colon:
            raise _unread(number, "expected 'key: value' under conventions")
        listing = key == "except" and not value
        if key != "except":
            continue
        names = []
        if value:
            if not (value.startswith("[") and value.endswith("]")):
                raise _unread(number, "except must be a list")
            names = [_unquoted(name.strip()) for name in value[1:-1].split(",")]
    return [name for name in names if name]


def _unread(number: int, why: str) -> Refused:
    return Refused(f"{CONFIG_FILE} line {number}: {why}")


def _uncommented(line: str) -> str:
    """The line up to a `#` that starts a comment, outside quotes."""
    quote = ""
    for at, character in enumerate(line):
        if quote:
            quote = "" if character == quote else quote
        elif character in "\"'":
            quote = character
        elif character == "#" and (at == 0 or line[at - 1].isspace()):
            return line[:at]
    return line


def _unquoted(text: str) -> str:
    found = re.fullmatch(r"([\"'])(.*)\1", text)
    return found.group(2) if found else text
