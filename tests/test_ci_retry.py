"""`gw ci-retry` reruns jobs that got no runner, and nothing else.

The forge is the stand-in from conftest. Nothing reaches the network.
"""

from __future__ import annotations

import json
import time

import pytest
from test_branches import cli
from test_stack_link import pull
from test_sync import origin

from worktrees import ci_retry
from worktrees.errors import Refused

SHA = "7" * 40
API = "repos/owner/repo/"
RUNS = f"{API}actions/runs?head_sha={SHA}&per_page=100"
LOST = "The job was not acquired by Runner of type hosted even after multiple attempts"
MINUTE = 60


def ago(minutes: float) -> str:
    return ci_retry._stamp(time.time() - minutes * MINUTE)


def a_run(id=12, conclusion="failure", ended=20, attempt=1, **extra) -> dict:
    return {
        "id": id,
        "name": "Tests",
        "path": ".github/workflows/tests.yml",
        "event": "push",
        "workflow_id": 5,
        "head_branch": "feature/x",
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "run_attempt": attempt,
        "updated_at": ago(ended),
        **extra,
    }


def lost_job(id=31) -> dict:
    return {
        "id": id,
        "name": "shell (macos-26)",
        "conclusion": "cancelled",
        "runner_id": 0,
        "steps": [],
        "created_at": "2026-12-24T16:43:55Z",
        "completed_at": "2026-12-24T16:59:22Z",
        "html_url": "https://github.com/owner/repo/actions/runs/12/job/31",
    }


def failed_job(id=32) -> dict:
    return {
        **lost_job(id),
        "name": "unit",
        "conclusion": "failure",
        "runner_id": 9,
        "steps": [{"name": "Run tests"}],
    }


def routes(*runs: dict, jobs=(), others=(), message=LOST, **paths) -> dict:
    api = {
        f"{API}pulls/7": pull(7, "main", "feature/x"),
        RUNS: {"total_count": len(runs), "workflow_runs": list(runs)},
        f"{API}actions/workflows/5/runs?branch=feature%2Fx&per_page=30": {
            "workflow_runs": [*runs, *others]
        },
        **paths,
    }
    for run in runs:
        base = f"{API}actions/runs/{run['id']}"
        api[f"{base}/jobs?filter=latest&per_page=100"] = {"jobs": list(jobs)}
        api[f"{base}/rerun-failed-jobs"] = {}
    for job in jobs:
        api[f"{API}check-runs/{job['id']}/annotations"] = [{"message": message}]
    return {"$api": api}


@pytest.fixture
def github(world, network):
    origin(world)
    return network


def retry(world, github, *args: str, code: int = 0) -> dict:
    env = github.env(XDG_STATE_HOME=str(world.root / "state"))
    proc = cli(world, "ci-retry", *(args or ("7",)), "--json", env=env)
    assert proc.returncode == code, proc.stderr
    return json.loads(proc.stdout) if code == 0 else {"stderr": proc.stderr}


def posts(github) -> list[str]:
    return [call[2] for call in github.network_calls() if "POST" in call]


def test_a_job_without_a_runner_is_rerun_once_its_pause_is_over(world, github):
    github.answer(routes(a_run(ended=16), jobs=[lost_job()]))
    result = retry(world, github)
    assert (result["state"], result["reran"]) == ("running", [12])
    assert [job["noRunner"] for job in result["jobs"]] == [True]
    assert posts(github) == [f"{API}actions/runs/12/rerun-failed-jobs"]


@pytest.mark.parametrize(
    ("attempt", "minutes"), [(1, 15), (2, 30), (3, 60), (4, 120), (5, 240), (9, 240)]
)
def test_the_pause_grows_with_each_attempt(world, github, attempt, minutes):
    github.answer(routes(a_run(ended=minutes - 2, attempt=attempt), jobs=[lost_job()]))
    result = retry(world, github)
    assert (result["state"], posts(github)) == ("waiting", [])
    assert 0 < ci_retry._seconds(result["next"]) - time.time() <= 2 * MINUTE

    github.answer(routes(a_run(ended=minutes + 1, attempt=attempt), jobs=[lost_job()]))
    assert retry(world, github)["reran"] == [12]


@pytest.mark.parametrize("jobs", [[failed_job()], [lost_job(), failed_job()]])
def test_a_failing_test_is_never_rerun(world, github, jobs):
    github.answer(routes(a_run(ended=600), jobs=jobs))
    result = retry(world, github)
    assert (result["state"], posts(github)) == ("failed", [])
    assert "unit" in [job["name"] for job in result["jobs"]]


def test_a_summary_job_that_failed_with_the_lost_one_is_rerun(world, github):
    """`validated` needs every other job, so it fails whenever one is lost."""
    summary = {**failed_job(), "name": "validated"}
    summary["created_at"] = summary["completed_at"]
    github.answer(routes(a_run(ended=16), jobs=[lost_job(), summary]))
    result = retry(world, github)
    assert result["reran"] == [12]
    assert [job["dependent"] for job in result["jobs"]] == [False, True]

    github.answer(routes(a_run(ended=16), jobs=[summary]))
    assert retry(world, github)["state"] == "failed"


def test_a_job_cancelled_for_another_reason_is_not_rerun(world, github):
    replaced = "Canceling since a higher priority waiting request exists"
    github.answer(routes(a_run(ended=600), jobs=[lost_job()], message=replaced))
    assert retry(world, github)["state"] == "failed"
    assert posts(github) == []


def test_a_run_that_failed_without_jobs_is_a_failure(world, github):
    github.answer(routes(a_run(conclusion="startup_failure")))
    assert retry(world, github)["jobs"][0]["conclusion"] == "startup_failure"


def test_a_rerun_waits_for_another_run_on_the_branch(world, github):
    busy = a_run(id=13, conclusion=None)
    github.answer(routes(a_run(ended=600), jobs=[lost_job()], others=[busy]))
    result = retry(world, github)
    assert (result["state"], posts(github)) == ("waiting", [])
    assert result["next"]


def test_only_the_newest_run_of_a_workflow_counts(world, github):
    github.answer(
        routes(a_run(id=12), a_run(id=14, conclusion="success"), jobs=[failed_job()])
    )
    assert retry(world, github)["state"] == "passed"


def test_an_unfinished_run_is_running(world, github):
    github.answer(routes(a_run(conclusion=None)))
    assert retry(world, github)["state"] == "running"


def test_it_gives_up_after_a_day_and_a_push_starts_again(world, github):
    file = world.root / "state" / "worktrees" / "ci-retry.json"
    file.parent.mkdir(parents=True)
    entry = {"sha": SHA, "since": ago(24 * 60 + 1), "read": ago(5), "first": ago(1500)}
    file.write_text(json.dumps({"github.com/owner/repo#7": entry}))
    github.answer(routes(a_run(ended=600), jobs=[lost_job()]))
    assert retry(world, github)["state"] == "gave-up"
    assert posts(github) == []

    entry["sha"] = "8" * 40
    file.write_text(json.dumps({"github.com/owner/repo#7": entry}))
    assert retry(world, github)["reran"] == [12]


def test_the_list_names_what_is_watched_until_it_closes(world, github):
    github.answer(routes(a_run(ended=1), jobs=[lost_job()]))
    retry(world, github)
    [(name, entry)] = retry(world, github, "--list")["watched"].items()
    assert name == "github.com/owner/repo#7"
    assert entry["state"] == "waiting"
    assert entry["next"]
    assert entry["path"] == str(world.repo.resolve())

    closed = pull(7, "main", "feature/x", state="closed", merged=True)
    github.answer(routes(a_run(), **{f"{API}pulls/7": closed}))
    assert retry(world, github)["state"] == "merged"
    assert retry(world, github, "--list")["watched"] == {}


def test_a_commit_watches_one_workflow(world, github):
    lint = a_run(id=20, path=".github/workflows/lint.yml", workflow_id=6)
    github.answer(routes(a_run(conclusion="success"), lint, jobs=[failed_job()]))
    args = ("--commit", SHA, "--workflow")
    assert retry(world, github, *args, "tests.yml")["state"] == "passed"
    assert retry(world, github, *args, "lint.yml")["state"] == "failed"


def test_a_refused_rerun_is_reported(world, github):
    answers = routes(a_run(ended=600), jobs=[lost_job()])
    answers["$api"][f"{API}actions/runs/12/rerun-failed-jobs"] = 1
    github.answer(answers)
    assert "did not rerun 12" in retry(world, github, code=3)["stderr"]


@pytest.mark.parametrize(
    "args", [("7", "--commit", SHA), ("--commit", SHA), ("--list", "7"), ("--wait",)]
)
def test_arguments_that_name_no_single_target_are_a_usage_error(world, github, args):
    retry(world, github, *args, code=2)
    assert github.network_calls() == []


def _waiting(state: str, due: float | None = None) -> dict:
    return {"state": state, "next": ci_retry._stamp(due) if due else None}


def test_wait_sleeps_until_the_rerun_is_due_and_returns_the_answer() -> None:
    clock = [1_000_000.0]
    answers = iter(
        [
            _waiting("waiting", clock[0] + 600),
            _waiting("running"),
            _waiting("waiting", clock[0] + 9000),
            _waiting("passed"),
        ]
    )
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock[0] += seconds

    result = ci_retry.wait(lambda: next(answers), lambda: clock[0], sleep)
    assert result["state"] == "passed"
    assert slept == [600, ci_retry.INTERVAL, ci_retry.GAPS[0]]


def test_wait_outlasts_a_lost_connection_but_not_a_dead_one() -> None:
    def reader_failing(times: int):
        calls = iter([_waiting("running"), *[None] * times, _waiting("passed")])

        def read() -> dict:
            answer = next(calls)
            if answer is None:
                raise Refused("no network")
            return answer

        return read

    def wait(times: int) -> dict:
        return ci_retry.wait(reader_failing(times), lambda: 0.0, lambda _: None)

    assert wait(ci_retry.READS - 1)["state"] == "passed"
    with pytest.raises(Refused):
        wait(ci_retry.READS)
