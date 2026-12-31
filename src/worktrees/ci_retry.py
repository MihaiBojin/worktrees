"""Rerun the GitHub Actions jobs that no runner picked up, and nothing else.

GitHub cancels a job that waits about fifteen minutes for a hosted runner. No
step of it ran, so a rerun is the remedy, spaced out because a shortage lasts
hours. Every other failure is an answer about the code, and goes to the caller.

A file in the user's state directory lists what is being watched, so an agent
that wakes up later knows what to look at. It is a cache: each step reads the
forge again before it acts.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from . import branch_forge, forge
from . import repo as R
from .errors import Refused
from .pr_merge import _pull, _request

# The pause after a run's first, second and later attempts, then how long one
# commit may go without a runner before a person has to decide.
GAPS = (15 * 60, 30 * 60, 60 * 60, 2 * 60 * 60, 4 * 60 * 60)
LIMIT = 24 * 60 * 60
INTERVAL = 60
# A run starts a few seconds after a push, so for this long none means "not yet".
GRACE = 2 * 60
# How many reads in a row may fail before --wait gives up.
READS = 10
# An entry nobody read for this long is about work that ended.
KEEP = 7 * 24 * 60 * 60

_OK = ("success", "skipped", "neutral")
_NO_RUNNER = "was not acquired by Runner"


def _stamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _seconds(stamp: object) -> float:
    try:
        return datetime.fromisoformat(str(stamp)).timestamp()
    except ValueError:
        raise Refused(f"GitHub returned an unreadable time: {stamp}") from None


def _rows(repository: str, path: str, key: str) -> list[dict]:
    """One page of a listing. More than a page is refused, never cut short."""
    _, answer = _request(repository, path)
    rows = answer.get(key)
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        raise Refused(f"GitHub returned no {key} for {path}")
    if type(answer.get("total_count")) is int and answer["total_count"] > len(rows):
        raise Refused(f"{path} has more than {len(rows)} {key}")
    return rows


def _runs(repository: str, sha: str, workflow: str) -> list[dict]:
    """The newest run of each workflow and event on `sha`."""
    newest: dict[tuple, dict] = {}
    for run in _rows(
        repository, f"actions/runs?head_sha={sha}&per_page=100", "workflow_runs"
    ):
        file = str(run.get("path") or "").split("@")[0].rsplit("/", 1)[-1]
        if workflow and file != workflow:
            continue
        key = (run.get("workflow_id"), run.get("event"))
        if key not in newest or run["id"] > newest[key]["id"]:
            newest[key] = run
    return list(newest.values())


def _no_runner(repository: str, job: dict) -> bool:
    if job.get("runner_id") or job.get("steps"):
        return False
    host, project = repository.split("/", 1)
    notes = forge.query(
        [
            "gh",
            "api",
            f"repos/{project}/check-runs/{job['id']}/annotations",
            "--hostname",
            host,
        ]
    )
    if notes is None:
        raise Refused(f"could not read why {job.get('name')} ended")
    return any(_NO_RUNNER in str(note.get("message")) for note in notes)


def _unsuccessful(repository: str, run: dict) -> list[dict]:
    bad = [
        job
        for job in _rows(
            repository,
            f"actions/runs/{run['id']}/jobs?filter=latest&per_page=100",
            "jobs",
        )
        if job.get("conclusion") not in _OK
    ]
    lost = {job["id"] for job in bad if _no_runner(repository, job)}
    # GitHub creates a job that needs others once those have ended, and every
    # other job when the run starts. So a job created after a lost one ended
    # was waiting for jobs, as a summary job does, and failed with them.
    # shortcut: it may have needed only other jobs. Read `needs` from the
    # workflow file if a real failure is ever rerun for this.
    ended = min(
        (_seconds(job.get("completed_at")) for job in bad if job["id"] in lost),
        default=float("inf"),
    )
    jobs = [
        {
            "name": str(job.get("name")),
            "conclusion": str(job.get("conclusion")),
            "noRunner": job["id"] in lost,
            "dependent": job["id"] not in lost
            and ended < float("inf")
            and _seconds(job.get("created_at")) >= ended,
            "link": str(job.get("html_url") or run.get("html_url") or ""),
        }
        for job in bad
    ]
    # A run can end badly with no job to show for it, as an invalid workflow does.
    return jobs or [
        {
            "name": str(run.get("name")),
            "conclusion": str(run.get("conclusion")),
            "noRunner": False,
            "dependent": False,
            "link": str(run.get("html_url") or ""),
        }
    ]


def _occupied(repository: str, run: dict) -> bool:
    """Whether another run of this workflow is unfinished on the same branch.
    A rerun could cancel it, where the two share a concurrency group."""
    from urllib.parse import quote

    _, answer = _request(
        repository,
        f"actions/workflows/{run['workflow_id']}/runs"
        f"?branch={quote(str(run.get('head_branch')), safe='')}&per_page=30",
    )
    return any(
        other.get("id") != run["id"] and other.get("status") != "completed"
        for other in answer.get("workflow_runs") or []
    )


def _rerun(repository: str, run: dict) -> None:
    host, project = repository.split("/", 1)
    path = f"repos/{project}/actions/runs/{run['id']}/rerun-failed-jobs"
    proc = forge._run(["gh", "api", path, "--hostname", host, "--method", "POST"])
    if proc is None or proc.returncode:
        reason = proc.stderr.strip() if proc is not None else ""
        raise Refused(f"GitHub did not rerun {run['id']}: {reason or 'no answer'}")


def step(
    number: int | None,
    commit: str,
    workflow: str,
    now: float | None = None,
    *,
    expected: tuple[str, str] | None = None,
    before_rerun: Callable[[], object] | None = None,
) -> dict:
    """Read one pull request or commit, and rerun what is due."""
    now = time.time() if now is None else now
    selected = (
        ("gh", expected[0])
        if before_rerun and expected
        else branch_forge.provider(R.remote())
    )
    if selected is None or selected[0] != "gh":
        raise Refused("gw ci-retry supports GitHub Actions")
    repository = selected[1]
    sha, over = commit, ""
    if number is not None:
        pull = _pull(repository, number)
        sha = str(pull["head"].get("sha"))
        if expected and (
            (repository, sha) != expected or pull.get("draft") is not False
        ):
            raise Refused(f"#{number} changed before the retry")
        if pull.get("state") != "open":
            over = "merged" if pull.get("merged") else "closed"
    key = f"{repository}#{number}" if number is not None else f"{repository}@{sha}"
    key += f":{workflow}" if workflow else ""
    before = load().get(key, {})
    if before.get("sha") != sha:
        before = {}
    result: dict = {
        "repository": repository,
        "number": number,
        "workflow": workflow,
        "sha": sha,
        "state": over,
        "jobs": [],
        "reran": [],
        "since": None,
        "next": None,
    }
    if not over:
        _decide(repository, result, before, now, before_rerun)
    _save(
        key,
        None
        if over
        else {
            **{k: result[k] for k in ("sha", "state", "since", "next")},
            "path": "" if before_rerun else R.toplevel().value,
            "first": before.get("first") or _stamp(now),
            "read": _stamp(now),
        },
        now,
    )
    return result


def _decide(
    repository: str,
    result: dict,
    before: dict,
    now: float,
    before_rerun: Callable[[], object] | None = None,
) -> None:
    runs = _runs(repository, result["sha"], result["workflow"])
    if not runs:
        first = _seconds(before["first"]) if before.get("first") else now
        result["state"] = "running" if now - first < GRACE else "no-runs"
        return
    done = [run for run in runs if run.get("status") == "completed"]
    bad = {
        run["id"]: _unsuccessful(repository, run)
        for run in done
        if run.get("conclusion") not in _OK
    }
    result["jobs"] = [job for jobs in bad.values() for job in jobs]
    if any(not (job["noRunner"] or job["dependent"]) for job in result["jobs"]):
        result["state"] = "failed"
        return
    if not bad:
        result["state"] = "running" if len(done) < len(runs) else "passed"
        # The clock runs from the first lost job until the commit settles.
        if result["state"] == "running":
            result["since"] = before.get("since")
        return
    result["since"] = before.get("since") or _stamp(now)
    if now - _seconds(result["since"]) >= LIMIT:
        result["state"] = "gave-up"
        return
    result["state"], pauses = "waiting", []
    for run in done:
        if run["id"] not in bad:
            continue
        attempt = max(int(run.get("run_attempt") or 1), 1)
        due = _seconds(run.get("updated_at")) + GAPS[min(attempt, len(GAPS)) - 1]
        if due > now:
            pauses.append(due)
        elif _occupied(repository, run):
            pauses.append(now + INTERVAL)
        else:
            if before_rerun:
                before_rerun()
            _rerun(repository, run)
            result["reran"].append(run["id"])
    if result["reran"] or len(done) < len(runs):
        result["state"] = "running"
    if pauses:
        result["next"] = _stamp(min(pauses))


def wait(
    reader: Callable[[], dict],
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Step until the answer needs somebody. It can take LIMIT."""
    result, missed = reader(), 0
    while result["state"] in ("running", "waiting"):
        pause: float = INTERVAL
        if result["state"] == "waiting" and result["next"]:
            # Never longer than the first gap: the head can move meanwhile.
            pause = min(max(_seconds(result["next"]) - now(), INTERVAL), GAPS[0])
        sleep(pause)
        try:
            result, missed = reader(), 0
        except Refused:
            missed += 1
            if missed == READS:
                raise
    return result


# --------------------------------------------------------------------------
# The list of what is watched
# --------------------------------------------------------------------------


def path() -> Path:
    state = os.environ.get("XDG_STATE_HOME", "")
    base = Path(state) if os.path.isabs(state) else Path.home() / ".local" / "state"
    return base / "worktrees" / "ci-retry.json"


def load() -> dict[str, dict]:
    try:
        entries = json.loads(path().read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(entries, dict):
        return {}
    return {k: v for k, v in entries.items() if isinstance(v, dict)}


def _save(key: str, entry: dict | None, now: float) -> None:
    """Replace one entry, or drop it, under a lock other sessions honour."""
    import fcntl

    file = path()
    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entries = {
            k: v
            for k, v in load().items()
            if k != key and str(v.get("read")) > _stamp(now - KEEP)
        }
        if entry is not None:
            entries[key] = entry
        with tempfile.NamedTemporaryFile(
            mode="w", dir=file.parent, prefix=file.name + ".", delete=False
        ) as stream:
            json.dump(entries, stream, indent=2, sort_keys=True)
            stream.write("\n")
        os.replace(stream.name, file)
