"""Repository permissions and forge labels shared by shipping and the queue."""

from __future__ import annotations

import fcntl
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from . import ci, ci_retry, forge
from .errors import Refused

LABELS = ("queued", "donotqueue", "donotmerge", "shipit", "askahuman")
PREFIX = "worktrees:"


class Held(Refused):
    """A label stopped a write before submission."""


def _file() -> Path:
    return ci_retry.path().with_name("queue.json")


def allowed() -> dict[str, list[int]]:
    try:
        data = json.loads(_file().read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise Refused(f"cannot read queue permissions: {exc}") from None
    if not isinstance(data, dict) or not all(
        isinstance(value, list)
        and len(value) == 2
        and all(type(n) is int and n > 0 for n in value)
        for value in data.values()
    ):
        raise Refused("invalid queue permissions")
    return data


def configure(name: str, allow: bool) -> None:
    project = Project(name)
    identity = project.identity() if allow else None
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entries = allowed()
        if identity:
            if any(
                other != name
                and other.split("/", 1)[0] == project.host
                and ids[0] == identity[0]
                for other, ids in entries.items()
            ):
                raise Refused("this project is already allowed under another path")
            entries[name] = identity
        else:
            entries.pop(name, None)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, sort_keys=True) + "\n")
        tmp.replace(path)


def labels(row: dict) -> set[str]:
    values = row.get("labels")
    if not isinstance(values, list):
        raise Refused("could not verify review labels")
    names = set()
    for item in values:
        name = item.get("name") if isinstance(item, dict) else item
        if not isinstance(name, str) or not name:
            raise Refused("unreadable review label")
        if name.lower().startswith(PREFIX):
            names.add(name.lower()[len(PREFIX) :])
    return names


def _id(row: dict) -> int:
    value = row.get("id")
    if type(value) is not int or value < 1:
        raise Refused("missing forge identity")
    return value


@dataclass(frozen=True)
class Project:
    name: str

    def __post_init__(self) -> None:
        parts = self.name.split("/")
        if (
            len(parts) < 3
            or not self.host.startswith(("github.", "gitlab."))
            or (self.github and len(parts) != 3)
            or any(not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", p) for p in parts)
        ):
            raise Refused("use HOST/OWNER/REPO on a GitHub or GitLab host")

    @property
    def host(self) -> str:
        return self.name.split("/", 1)[0]

    @property
    def github(self) -> bool:
        return self.host.startswith("github.")

    @property
    def root(self) -> str:
        path = self.name.split("/", 1)[1]
        return "repos/" + path if self.github else "projects/" + quote(path, safe="")

    def api(self, path: str) -> list[str]:
        return ["gh" if self.github else "glab", "api", path, "--hostname", self.host]

    def read(self, path: str) -> dict:
        row = forge.document(self.api(path))
        if row is None:
            raise Refused(f"could not read {path} on {self.host}")
        return row

    def pages(self, path: str) -> list[dict]:
        rows = forge.pages([*self.api(path), "--paginate"])
        if rows is None:
            raise Refused(f"could not list {path} on {self.host}")
        return rows

    def write(self, method: str, path: str, *fields: str) -> None:
        args = [*self.api(path), "--method", method]
        for field in fields:
            args.extend(["--raw-field", field])
        proc = forge._execute(args)
        if proc is None:
            raise Refused(f"could not confirm {method} {path} on {self.host}")

    def identity(self) -> list[int]:
        project = self.read(self.root)
        path = project.get("full_name" if self.github else "path_with_namespace")
        if (
            not isinstance(path, str)
            or path.lower() != self.name.split("/", 1)[1].lower()
        ):
            raise Refused(f"could not verify {self.name}")
        return [_id(project), _id(self.read("user"))]

    def authorize(self) -> list[int]:
        identity = allowed().get(self.name)
        if not identity or self.identity() != identity:
            raise Refused(f"{self.name} is not allowed for this account and project")
        return identity

    def issue(self, number: int) -> str:
        kind = "issues" if self.github else "merge_requests"
        return f"{self.root}/{kind}/{number}"

    def review(self, number: int) -> dict:
        if self.github:
            from .pr_merge import _pull

            return _pull(self.name, number)
        row = self.read(self.issue(number))
        if (
            row.get("iid") != number
            or type(row.get("project_id")) is not int
            or row["project_id"] != row.get("target_project_id")
        ):
            raise Refused(f"could not verify merge request !{number}")
        return row

    def opened(self) -> list[dict]:
        if self.github:
            from .stack_link import open_pulls

            return open_pulls(self.name)
        return self.pages(
            self.root + "/merge_requests?state=opened&scope=all&per_page=100"
        )

    def mark(self, number: int, names: list[str]) -> dict:
        row = self.review(number)
        if row.get("state") != ("open" if self.github else "opened"):
            raise Refused("the review is not open")
        before = labels(row)
        if "queued" in names and "donotqueue" in before:
            raise Refused("worktrees:donotqueue prevents enrollment")
        missing = [PREFIX + name for name in names if name not in before]
        path = self.issue(number)
        if missing:
            if self.github:
                existing = self.pages(self.root + "/labels?per_page=100")
                for name in missing:
                    if not any(r.get("name") == name for r in existing):
                        self.write(
                            "POST",
                            self.root + "/labels",
                            "name=" + name,
                            "color=1d76db",
                        )
                self.write(
                    "POST", path + "/labels", *["labels[]=" + n for n in missing]
                )
            else:
                self.write("PUT", path, "add_labels=" + ",".join(missing))
            row = self.review(number)
        current = labels(row)
        if not set(names) <= current or ("queued" in names and "donotqueue" in current):
            raise Refused("could not confirm the requested labels")
        return {
            "number": number,
            "labels": sorted(current),
            "url": row.get("html_url" if self.github else "web_url"),
            "status": "queued" if "queued" in names else "marked",
        }

    def enrollment(self, number: int, user: int) -> None:
        endpoint = "events" if self.github else "resource_label_events"
        rows = self.pages(f"{self.issue(number)}/{endpoint}?per_page=100")
        events = [
            r
            for r in rows
            if isinstance(r.get("label"), dict)
            and r["label"].get("name") == PREFIX + "queued"
            and (
                r.get("event") in ("labeled", "unlabeled")
                if self.github
                else r.get("action") in ("add", "remove")
            )
        ]
        last = max(events, key=_id, default={})
        actor = last.get("actor" if self.github else "user")
        if (
            not isinstance(actor, dict)
            or _id(actor) != user
            or (
                last.get("event") != "labeled"
                if self.github
                else last.get("action") != "add"
            )
        ):
            raise Refused("queue label was not applied by the authorized account")

    def comment(self, number: int, sha: str, kind: str) -> None:
        endpoint = "comments" if self.github else "notes"
        path = f"{self.issue(number)}/{endpoint}"
        marker = f"<!-- worktrees:{kind} {sha} -->"
        user = _id(self.read("user"))
        for row in self.pages(path + "?per_page=100"):
            author = row.get("user" if self.github else "author")
            if (
                isinstance(author, dict)
                and author.get("id") == user
                and marker in str(row.get("body"))
            ):
                return
        text = (
            f"Worktrees picked up commit `{sha}` for processing."
            if kind == "pickup"
            else f"Merge aborted for `{sha}` due to label `worktrees:donotmerge`."
        )
        self.write("POST", path, f"body={text}\n\n{marker}")

    def check(
        self,
        number: int,
        sha: str,
        base: str,
        *,
        queued: bool = False,
        automated: bool = False,
        comment: bool = True,
    ) -> dict:
        """Read the actual head and labels again immediately before a write."""
        identity = None
        if queued:
            identity = self.authorize()
            self.enrollment(number, identity[1])
        row = self.review(number)
        if self.github:
            head = row["head"].get("sha")
            target = row["base"].get("ref")
            project = row["base"]["repo"].get("id")
        else:
            head = row.get("sha")
            target = row.get("target_branch")
            project = row.get("target_project_id")
        if (
            not isinstance(sha, str)
            or not ci._SHA.fullmatch(sha)
            or head != sha
            or (base and target != base)
            or (identity and project != identity[0])
            or row.get("state") != ("open" if self.github else "opened")
            or row.get("draft") is not False
        ):
            raise Refused(f"review {number} changed before submission")
        names = labels(row)
        if (queued or automated) and "donotqueue" in names:
            raise Held("worktrees:donotqueue excludes this review")
        if queued and "queued" not in names:
            raise Held("worktrees:queued is missing")
        if "donotmerge" in names:
            if comment:
                self.comment(number, sha, "veto")
            raise Held("merge aborted due to worktrees:donotmerge")
        if "askahuman" in names:
            raise Held("worktrees:askahuman requires human review")
        return row
