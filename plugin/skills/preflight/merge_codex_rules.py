"""Prepare current Worktrees rules while preserving unrelated policy."""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

# The forbidden rules earlier bundles shipped, matched by pattern and exact
# justification so a user's own restriction on the same command stays.
RETIRED = [
    (["git", "push"], "Use gw push."),
    (["git", "push", ["--force", "--force-with-lease"]], "Use gw push."),
    (
        ["git", "push", ["--force", "-f"]],
        "Use a normal push or an explicitly authorized lease.",
    ),
    (["git", "rebase"], "Use gw fast-forward, and gw fast-forward --continue."),
    (["gh", ["pr", "stack"], "merge"], "Use gw merge."),
    (
        ["gh", "api"],
        "Use gw merge or gw stack-link for writes, "
        "and gh pr view or gw ci-checks for reads.",
    ),
]


def literal_rules(text: str) -> list[tuple[object, object, str, ast.Expr]]:
    rules = []
    for node in ast.parse(text).body:
        if not (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "prefix_rule"
        ):
            continue
        fields = {kw.arg: kw.value for kw in node.value.keywords}
        try:
            pattern = ast.literal_eval(fields["pattern"])
            decision = (
                ast.literal_eval(fields["decision"])
                if "decision" in fields
                else "allow"
            )
        except (KeyError, ValueError, TypeError):
            continue
        rules.append(
            (pattern, decision, ast.get_source_segment(text, node) or "", node)
        )
    return rules


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    target = parser.parse_args().target
    source = Path(__file__).with_name("worktrees.rules")
    try:
        try:
            held = target.read_bytes().decode("utf-8")
        except FileNotFoundError:
            held = ""
        for pattern, decision, _, node in reversed(literal_rules(held)):
            call = node.value
            assert isinstance(call, ast.Call)
            if decision == "forbidden" and any(
                field.arg == "justification"
                and isinstance(field.value, ast.Constant)
                and (pattern, field.value.value) in RETIRED
                for field in call.keywords
            ):
                data = held.encode("utf-8")
                lines = data.splitlines(keepends=True)
                start = sum(map(len, lines[: node.lineno - 1])) + node.col_offset
                assert node.end_lineno is not None and node.end_col_offset is not None
                end = sum(map(len, lines[: node.end_lineno - 1])) + node.end_col_offset
                held = (data[:start] + data[end:]).decode("utf-8")
        existing = [
            (pattern, decision) for pattern, decision, _, _ in literal_rules(held)
        ]
        wanted = source.read_text(encoding="utf-8")
        missing = [
            code
            for pattern, decision, code, _ in literal_rules(wanted)
            if (pattern, decision) not in existing
        ]
    except (OSError, UnicodeError, SyntaxError) as exc:
        print(f"Cannot prepare rules for {target}: {exc}", file=sys.stderr)
        return 1
    if missing:
        held += ("\n\n" if held else "") + "\n".join(missing) + "\n"
    sys.stdout.buffer.write(held.encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
