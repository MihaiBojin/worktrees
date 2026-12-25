#!/bin/bash
set -ueo pipefail

# pre-commit runs this at pre-push. On macOS it runs the tests that CI's macOS
# job runs, and a failure stops the push. Once the push lands, it gives the
# pushed commit the status macos-local, and tests.yml skips its macOS job for
# a commit that has it. On any other system it does nothing.

[ "$(uname -s)" = Darwin ] || exit 0

# git points a hook at the repository being pushed with GIT_DIR and the like.
# The tests build their own repositories and would write to this one instead.
# shellcheck disable=SC2046 # one name a word
unset $(git rev-parse --local-env-vars)

uv run --all-extras --locked pytest tests/test_assessment.py -q -rs

# The tests ran on the working tree, which is the pushed commit only when HEAD
# is that commit and nothing is changed or untracked.
sha="${PRE_COMMIT_TO_REF:-}"
if [ -z "$sha" ] || [ "$(git rev-parse HEAD)" != "$sha" ] || [ -n "$(git status --porcelain)" ]; then
    echo "macos-local: the checkout is not the pushed commit, so CI runs the macOS job." >&2
    exit 0
fi

url="${PRE_COMMIT_REMOTE_URL:-}"
case "$url" in
    *github.com[:/]*) ;;
    *) exit 0 ;;
esac
repo="$(printf '%s\n' "$url" | sed -E 's#\.git/?$##; s#^.*github\.com[:/]##')"
description="tests/test_assessment.py passed on macOS $(sw_vers -productVersion) $(uname -m)"

# GitHub refuses a status for a commit it does not have yet, and the push
# starts only after this hook exits, so a detached loop retries for a minute.
# shellcheck disable=SC2016 # the loop expands its own arguments
nohup bash -c '
    for _ in $(seq 30); do
        gh api --method POST "repos/$1/statuses/$2" -f state=success \
            -f context=macos-local -f description="$3" && exit 0
        sleep 2
    done
' _ "$repo" "$sha" "$description" </dev/null >/dev/null 2>&1 &
