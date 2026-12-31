"""A repository fixture that needs no global config, key, forge or network.

GIT_CONFIG_GLOBAL carries the weight: without it git still reads
$HOME/.gitconfig, and setting HOME alone still leaves $XDG_CONFIG_HOME/git/
config. On a machine with commit.gpgsign=true a fixture inheriting it fails at
the first commit and every assertion after that is meaningless.

XDG_CONFIG_HOME points at the test's own directory as well. GIT_CONFIG_GLOBAL
does not reach git/ignore there, the default core.excludesFile, and a
developer's global ignore list would otherwise decide what a test sees as
ignored.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

SRC = str(Path(__file__).resolve().parents[1] / "src")


@pytest.hookimpl(tryfirst=True)
def pytest_xdist_auto_num_workers(config: pytest.Config) -> int | None:
    """Leave room for a second suite and the subprocesses each worker starts."""
    if (
        sys.platform == "darwin"
        and config.option.numprocesses == "auto"
        and not os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    ):
        return max(1, (os.cpu_count() or 1) // 2)
    return None


def _path() -> str:
    """The PATH a driven test runs under, with this machine's git first.

    `/usr/bin` came first for a long time, which on macOS is Apple's stub
    rather than the git a person here runs. It re-execs the real binary, so
    every call paid for it twice, and after an Xcode update it answers every
    command with exit 69 until somebody accepts a licence. CI never saw
    either, because on Linux that path is a real git.

    Still a list rather than `os.environ["PATH"]`: a test inherits no more of
    the machine than it needs.
    """
    found = shutil.which("git")
    first = [str(Path(found).parent)] if found else []
    rest = [
        d
        for d in ("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin")
        if d not in first
    ]
    return os.pathsep.join([*first, *rest])


PATH = _path()

# Fixed dates make the first commit's sha a constant, so a test may assert on
# a literal one. WORKTREES_OFFLINE stops a command syncing before it runs,
# which would fetch a remote at github.com for real; `Network.env` clears it.
# WORKTREES_AUDIT=off keeps a test from writing an audit log it never reads;
# tests/test_audit.py turns it on, at a directory of its own.
ENV = {
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@localhost",
    "GIT_AUTHOR_DATE": "@1700000000 +0000",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@localhost",
    "GIT_COMMITTER_DATE": "@1700000000 +0000",
    "WORKTREES_OFFLINE": "1",
    "WORKTREES_AUDIT": "off",
}


class World:
    """One repository, its worktrees, and a git that runs against it."""

    def __init__(self, root: Path, cli_bin: Path) -> None:
        self.cli_bin = cli_bin
        self.root = root
        self.repo = root / "repo"
        self.parent = root

    def git(self, *args: str, at: Path | None = None) -> str:
        proc = subprocess.run(
            ["git", "-C", str(at or self.repo), *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()

    def commit(self, name: str, body: str = "x", at: Path | None = None) -> str:
        (at or self.repo).joinpath(name).write_text(body)
        self.git("add", "--", name, at=at)
        self.git("commit", "--quiet", "-m", name, at=at)
        return self.git("rev-parse", "HEAD", at=at)

    def worktree(self, branch: str, base: str = "main") -> Path:
        """The derived layout: <PARENT>/.worktrees/<branch>/<repo>."""
        path = self.parent / ".worktrees" / branch / self.repo.name
        path.parent.mkdir(parents=True, exist_ok=True)
        self.git("worktree", "add", "--quiet", "-b", branch, str(path), base)
        return path

    def merged_worktree(self, branch: str) -> Path:
        """A clean worktree whose side-branch tip is merged with two parents."""
        path = self.worktree(branch)
        self.commit("merged-" + branch.replace("/", "-"), at=path)
        self.git("merge", "--quiet", "--no-ff", "-m", "merge " + branch, branch)
        return path

    def merged_branch(self, branch: str) -> str:
        """A loose branch with its tip merged through a merge commit."""
        path = self.merged_worktree(branch)
        sha = self.git("rev-parse", f"refs/heads/{branch}")
        self.git("worktree", "remove", str(path))
        return sha

    def sibling(self, name: str, branch: str) -> Path:
        """A second repository beside this one, with a worktree of its own.

        The repository name goes last in the derived layout, so repositories
        side by side share `<PARENT>/.worktrees` without colliding.
        """
        other = self.root / name
        self.git("init", "--quiet", "-b", "main", str(other))
        self.commit("README", at=other)
        path = self.parent / ".worktrees" / branch / name
        path.parent.mkdir(parents=True, exist_ok=True)
        self.git(
            "worktree", "add", "--quiet", "-b", branch, str(path), "main", at=other
        )
        return path


def argv(entry: str, *args: str) -> list[str]:
    """Run `entry` from this checkout's source, without installing it.

    `entry` is a command as typed: `gw prune` calls the `gw` entry point with
    `prune` as its first argument, and `main` is the one `worktrees` installs.
    """
    name, *words = entry.split()
    return [
        sys.executable,
        "-c",
        f"from worktrees.cli import {name}; raise SystemExit({name}())",
        *words,
        *args,
    ]


def env_for(world: World) -> dict[str, str]:
    """What a driven test hands the console script it runs.

    One copy. There were five, and the PATH inside them had to be wrong five
    times before it was noticed once.
    """
    return {
        "PATH": PATH,
        "PYTHONPATH": SRC,
        "HOME": str(world.root),
        "GIT_CONFIG_GLOBAL": str(world.root / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
        **ENV,
    }


def online(world: World) -> dict[str, str]:
    """`env_for` with sync allowed, for a test whose remotes are on this disk."""
    env = env_for(world)
    del env["WORKTREES_OFFLINE"]
    return env


@pytest.fixture(scope="session")
def cli_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("cli")
    gw = directory / "gw"
    gw.write_text(
        f"#!{sys.executable}\nfrom worktrees.cli import gw\nraise SystemExit(gw())\n"
    )
    gw.chmod(0o555)
    return directory


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli_bin: Path) -> World:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    # A commit or merge can start `git maintenance run --auto` in the
    # background, whose lock files land in the snapshots tests compare.
    (tmp_path / "gitconfig").write_text(
        "[init]\n\tdefaultBranch = main\n"
        "[maintenance]\n\tauto = false\n"
        "[gc]\n\tauto = 0\n"
    )

    w = World(tmp_path, cli_bin)
    w.repo.mkdir()
    subprocess.run(
        ["git", "init", "--quiet", "-b", "main", str(w.repo)],
        check=True,
        capture_output=True,
    )
    w.commit("README")
    monkeypatch.chdir(w.repo)
    return w


@pytest.fixture(autouse=True)
def no_audit_log(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that calls `cli.main` in-process, with or without `world`,
    writes nothing under the home directory of whoever runs the suite."""
    monkeypatch.setenv("WORKTREES_AUDIT", "off")


@pytest.fixture(autouse=True)
def fresh_log() -> None:
    """Every test asserts on the git calls its own run issued."""
    from worktrees.git import options

    options.log.clear()
    options.verbose = bool(os.environ.get("WT_VERBOSE"))


END = "\x1eend-of-call\x1e"


@pytest.fixture(scope="session")
def network_tools(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One immutable set per worker. The invocation path locates each test's data."""
    bin_dir = tmp_path_factory.mktemp("network-tools")
    real_git = shutil.which("git")
    assert real_git
    # git runs on every call a command makes, forty in one gwp, so its
    # wrapper is sh: a Python one costs an interpreter start each time.
    # A record is its argv NUL-terminated, then END, in one write.
    record = (
        f'printf \'%s\\0\' "$tool" "$@" \'{END}\' >> "${{0%/*}}/../network-calls.log"'
    )
    (bin_dir / "git").write_text(
        "#!/bin/sh\n"
        "tool=git\n"
        f"{record}\n"
        f"real={shlex.quote(real_git)}\n"
        'if [ "$1" = -C ]; then dir=$2; shift 2; set -- -C "$dir" "$@"; '
        "sub=$3; next=$4; remote=$5; else sub=$1; next=$2; remote=$3; fi\n"
        'if [ "$sub" = fetch ]; then exit "${WT_FETCH_CODE:-0}"; fi\n'
        # A push never leaves the machine: the remote is at github.com.
        'if [ "$sub" = push ]; then exit "${WT_PUSH_CODE:-0}"; fi\n'
        'if [ "$sub" = remote ] && [ "$next" = set-head ]; then\n'
        '    if [ -n "$WT_HEAD_CODE" ]; then exit "$WT_HEAD_CODE"; fi\n'
        '    if [ "$1" = -C ]; then set -- -C "$2"; else set --; fi\n'
        '    exec "$real" "$@" symbolic-ref "refs/remotes/$remote/HEAD" '
        '"refs/remotes/$remote/main"\n'
        "fi\n"
        'exec "$real" "$@"\n'
    )
    script = (
        f"#!{sys.executable}\n"
        "import json, os, pathlib, sys\n"
        "root = pathlib.Path(sys.argv[0]).parent.parent\n"
        "log = root / 'network-calls.log'\n"
        "responses = root / 'network-responses.json'\n"
        "tool = pathlib.Path(sys.argv[0]).name\n"
        "args = sys.argv[1:]\n"
        "with log.open('ab') as stream:\n"
        "    stream.write(os.fsencode('\\0'.join([tool, *args, "
        f"{END!r}]) + '\\0'))\n"
        "if os.environ.get('WT_FORGE_CODE'):\n"
        "    sys.exit(int(os.environ['WT_FORGE_CODE']))\n"
        "if args[:2] == ['auth', 'status']:\n"
        "    sys.exit(int(os.environ.get('WT_AUTH_CODE', '0')))\n"
        "if args[:1] == ['api']:\n"
        "    records = json.loads(responses.read_text()).get('$api', {})\n"
        "    answer = records.get(args[1])\n"
        "    if isinstance(answer, dict) and '$sequence' in answer:\n"
        "        import hashlib\n"
        "        key = hashlib.sha256(args[1].encode()).hexdigest()\n"
        "        counter = responses.with_name(key)\n"
        "        seen = int(counter.read_text()) if counter.exists() else 0\n"
        "        counter.write_text(str(seen + 1))\n"
        "        sequence = answer['$sequence']\n"
        "        answer = sequence[min(seen, len(sequence) - 1)]\n"
        "    if answer is None: sys.exit(1)\n"
        "    if isinstance(answer, int): sys.exit(answer)\n"
        "    if '--include' in args:\n"
        "        status = answer.get('$http', 200) "
        "if isinstance(answer, dict) else 200\n"
        "        body = answer.get('$body', answer) "
        "if isinstance(answer, dict) else answer\n"
        "        print(f'HTTP/2.0 {status} Status\\n' "
        "+ 'Content-Type: application/json\\n')\n"
        "        print(json.dumps(body))\n"
        "        sys.exit(0 if status < 400 else 1)\n"
        # `$fail` is a body printed at exit 1, as gh and glab print an
        # error response's.
        "    if isinstance(answer, dict) and '$fail' in answer:\n"
        "        print(json.dumps(answer['$fail']))\n"
        "        sys.exit(1)\n"
        "    for page in answer['$pages'] if isinstance(answer, dict) "
        "and '$pages' in answer else [answer]:\n"
        "        print(json.dumps(page))\n"
        "    sys.exit(0)\n"
        # A review read: `$view` is one answer, or a list of answers
        # given in turn, the last one repeated. `$views` holds the same
        # for the review a number names, counted on its own.
        "if args[1:2] == ['view']:\n"
        "    data = json.loads(responses.read_text())\n"
        "    selector = args[2] if len(args) > 2 else ''\n"
        "    answers = data.get('$views', {}).get(selector, data.get('$view'))\n"
        "    counter = responses.with_name(\n"
        "        'view-count-' + selector\n"
        "        if selector in data.get('$views', {}) else 'view-count')\n"
        "    seen = int(counter.read_text()) if counter.exists() else 0\n"
        "    counter.write_text(str(seen + 1))\n"
        "    if isinstance(answers, list):\n"
        "        last = len(answers) - 1\n"
        "        answers = answers[min(seen, last)] if answers else None\n"
        "    if answers is None: sys.exit(1)\n"
        "    if isinstance(answers, int): sys.exit(answers)\n"
        "    print(json.dumps(answers))\n"
        "    sys.exit(0)\n"
        # A write: `$edit` is the exit code of a moved base, and
        # `$create` the URL of the request opened, or its exit code.
        "if args[1:2] in (['edit'], ['update']):\n"
        "    sys.exit(json.loads(responses.read_text()).get('$edit', 0))\n"
        "if args[1:2] == ['create']:\n"
        "    made = json.loads(responses.read_text()).get(\n"
        "        '$create', 'https://github.com/owner/repo/pull/99')\n"
        "    if isinstance(made, int): sys.exit(made)\n"
        "    print(made)\n"
        "    sys.exit(0)\n"
        "flag = '--head' if tool == 'gh' else '--source-branch'\n"
        "branch = args[args.index(flag) + 1]\n"
        "answer = json.loads(responses.read_text()).get(branch, [])\n"
        # A dict answers each gh --state on its own.
        "if isinstance(answer, dict):\n"
        "    answer = answer.get(args[args.index('--state') + 1], [])\n"
        "if isinstance(answer, int):\n"
        "    sys.exit(answer)\n"
        "print(json.dumps(answer))\n"
    )
    for name in ("git", "gh", "glab"):
        path = bin_dir / name
        if name != "git":
            path.write_text(script)
        path.chmod(0o555)
    return bin_dir


class Network:
    """Process wrappers that record calls and answer only network operations."""

    def __init__(self, world: World, tools: Path) -> None:
        self.world = world
        self.bin = world.root / "network-bin"
        self.bin.mkdir()
        for name in ("git", "gh", "glab"):
            (self.bin / name).symlink_to(tools / name)
        self.log = world.root / "network-calls.log"
        self.responses = world.root / "network-responses.json"
        self.responses.write_text("{}")

    def intercept(self, code: str) -> None:
        """Run `code` inside a Python git wrapper before the usual answers.

        Slower than the sh one, so only a test that races git uses it. The
        code is indented four spaces and sees real_git, prefix, args and
        command.
        """
        real_git = shutil.which("git")
        # Replace only this test's link, never the worker's shared executable.
        git = self.bin / "git"
        git.unlink()
        git.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, subprocess, sys\n"
            f"real_git = {real_git!r}\n"
            "args = sys.argv[1:]\n"
            f"with open({str(self.log)!r}, 'ab') as stream:\n"
            "    stream.write(os.fsencode('\\0'.join(['git', *args, "
            f"{END!r}]) + '\\0'))\n"
            "prefix = args[:2] if args[:1] == ['-C'] else []\n"
            "command = args[len(prefix):]\n"
            "if True:\n"
            f"{code}"
            "if command[:1] == ['fetch']:\n"
            "    sys.exit(int(os.environ.get('WT_FETCH_CODE', '0')))\n"
            "if command[:1] == ['push']:\n"
            "    sys.exit(int(os.environ.get('WT_PUSH_CODE', '0')))\n"
            "if command[:2] == ['remote', 'set-head']:\n"
            "    if os.environ.get('WT_HEAD_CODE'):\n"
            "        sys.exit(int(os.environ['WT_HEAD_CODE']))\n"
            "    remote = command[2]\n"
            "    sys.exit(subprocess.call([real_git, *prefix, 'symbolic-ref', "
            "f'refs/remotes/{remote}/HEAD', f'refs/remotes/{remote}/main']))\n"
            "os.execv(real_git, [real_git, *args])\n"
        )

        git.chmod(0o755)

    def env(self, **extra: str) -> dict[str, str]:
        """Online, since every network call lands on these wrappers."""
        env = online(self.world)
        return {**env, "PATH": f"{self.bin}{os.pathsep}{env['PATH']}", **extra}

    def answer(self, responses: dict) -> None:
        import json

        self.responses.write_text(json.dumps(responses))

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        found: list[list[str]] = []
        call: list[str] = []
        for arg in os.fsdecode(self.log.read_bytes()).split("\0")[:-1]:
            if arg == END:
                found.append(call)
                call = []
            else:
                call.append(arg)
        return found

    def network_calls(self) -> list[list[str]]:
        found = []
        for call in self.calls():
            tool, *args = call
            if tool == "git" and args[:1] == ["-C"]:
                args = args[2:]
            if (
                tool in ("gh", "glab")
                or args[:1] in (["fetch"], ["push"])
                or args[:2] == ["remote", "set-head"]
            ):
                found.append(call)
        return found


@pytest.fixture
def network(world, network_tools):
    return Network(world, network_tools)


# Real shells, partial clones and the stand-in forge cost seconds a test.
# `pytest tests` skips them; `pytest tests -m integration` runs them, and CI
# runs both.
INTEGRATION_MODULES = ("test_shims", "test_partial_clone")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        fixtures = getattr(item, "fixturenames", ())
        module = getattr(getattr(item, "module", None), "__name__", "")
        if (
            "network" in fixtures
            or "forge_world" in fixtures
            or module in INTEGRATION_MODULES
        ):
            item.add_marker(pytest.mark.integration)
