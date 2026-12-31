---
name: preflight
description: >
  Use when the user calls preflight by name to check or configure Worktrees
  permissions and plugin setup in Claude Code or Codex, for the user
  account.
disable-model-invocation: true
allowed-tools:
  - Bash(gw check config --json)
  - Bash(jq:*)
  - Bash(mktemp)
  - Bash(diff -u:*)
  - Read
  - AskUserQuestion
---

# Set up gw and this plugin

`gw check config --json` checks a repository: the forge's CLI, GitHub's squash
defaults, whether the user's Claude Code and Codex enable the plugin, and the
shell plugin's release. This skill reports what it finds and writes the
permission rules, after asking.

[rules.json](rules.json) holds Claude Code's permission rules;
[worktrees.rules](worktrees.rules) holds Codex's. Both hold allow rules
only: the commands [ship-it](../ship-it/rights.md) publishes with. Any deny
rule comes from the user's own configuration. A plugin can write neither
itself.

It writes the user's own files only, never a repository's. A project install
of the plugin keeps its own version and conflicts with the user's.

An allow rule lets every session of that client run that
command without asking, not just ship-it. Write only the lines the user
approves in this run, and only after they approve them.

Use the current client's permission files. After step 2, Codex uses step 7;
Claude Code uses steps 3 to 6. Both continue with step 8.

Below, `RULES` is the absolute path of `rules.json` beside this file. Write it
out in every command, since nothing carries from one command to the next.

## 1. Check

```sh
gw check config --json
```

Report every check in `checks`: its `name`, `status` and `detail`, and its
`fix` when there is one. The status is `ok`, `missing`, `wrong` or
`skipped`. Exit 1 reports setup gaps: continue with those checks. When gw
refuses at exit 3, report what it said and stop. The `codex` check covers
plugin configuration; permission rules are checked separately in step 7,
even when every CLI check is `ok`.

These fixes are the user's to run, never this skill's:

- `forge-cli`: print the `gh auth login` or `glab auth login` command in
  `fix` for the user to run with `!`. A shell without the network, such as
  Codex's sandbox, fails this check too, so ask the user to run
  `gw check config` in their own shell first.
- `squash-defaults`: print the `gh api -X PATCH` command in `fix` for the
  user to run with `!`. It changes the repository's settings on GitHub.
  With it, GitHub writes each pull request's title and body as its squash
  commit when `gw merge` merges a stack's lower pull requests in one call.
- `claude-code` and `codex`: print the commands in `fix`, which install the
  plugin at user level.

`shell-plugin` reads the variable the fish or zsh plugin exports. This
session's shell inherits it from the shell that started the client, or has
none, so say that `gw check config` in the user's own shell answers for that
shell.

## 2. Which file

| client | permission file |
| --- | --- |
| Claude Code | `~/.claude/settings.json` |
| Codex | `${CODEX_HOME:-$HOME/.codex}/rules/worktrees.rules` |

The skill takes no scope. Given `project`, say that it no longer writes a
repository's files, and stop.

`TARGET` below is the chosen file's absolute path.

## 3. Which rules are missing

Where `TARGET` does not exist, every rule is missing. Otherwise:

```sh
jq --slurpfile want RULES '$want[0].permissions.allow - (.permissions.allow // [])' TARGET
```

When jq cannot read the file, stop: name the file and what jq said, and
change nothing. When the list is empty, say the file already carries
every rule, and go to step 8.

## 4. Ask about the rules

Write the file and every missing line in your reply, then ask: add them, or skip them. Say that the allow lines let any Claude
Code session commit, push, open, edit and merge reviews, rerun CI,
label reviews and process the allowed queue without asking.

## 5. Write the rules

Merge into a temporary file, show the change, then copy it over the target:

```sh
mktemp
jq --slurpfile want RULES '$want[0].permissions.allow as $w | .permissions.allow = (.permissions.allow // []) + ($w - (.permissions.allow // []))' TARGET > TEMP
diff -u TARGET TEMP
cp TEMP TARGET
```

`TEMP` is the path `mktemp` printed. For a `TARGET` that does not exist,
run the same program after `{} |` with `jq -n`, and `mkdir -p` the
directory before the copy.

Every other key keeps its value and its place, the rules already there keep
theirs, and each missing rule is appended once. jq rewrites the layout, with
two-space indentation. `cp` onto an existing file keeps that file's
permissions, which matters for a `~/.claude/settings.json` that holds
secrets in `env`.

Nothing here pre-approves the copy, so the client asks before it. Where it
refuses, print the `cp` command for the user to run with `!`, report the
rules as uninstalled, and continue with step 8.

## 6. Check the rules

Run step 3 again: the list is empty. Continue with step 8.

## 7. Codex permission rules

`MERGER` is the absolute path of [merge_codex_rules.py](merge_codex_rules.py)
beside this file. `TARGET` is the Codex permission file named in step 2.
Prepare a candidate without changing `TARGET`:

```sh
mktemp
python3 MERGER TARGET > TEMP
codex execpolicy check --rules TEMP -- gw push --json
codex execpolicy check --rules TEMP -- git push origin main
diff -u TARGET TEMP
```

`TEMP` is the path `mktemp` printed. Quote every path. If `TARGET` does not
exist, compare `/dev/null` with `TEMP`. A diff exits 1 when files differ;
that is the candidate to review. Stop this permission write if the merger
or Codex validation fails; show the error and leave `TARGET` unchanged.
If `codex` is unavailable, report that validation needs the Codex CLI and
leave the candidate for the user to validate and install.

The merger appends missing literal patterns and decisions. It removes a
`forbidden` rule only when its pattern and justification both match one in
its `RETIRED` list, the denials earlier bundles shipped for `git push`,
`git rebase`, `gh pr merge`, `gh stack merge` and `gh api`. It preserves
other rules and comments, including custom push restrictions. It never
executes the target as Python. Codex validates the candidate's syntax; the
strictest matching decision wins. A remaining custom `prompt` or
`forbidden` rule still applies and must be reported.

If the diff is empty, report that the file already carries the rules and
continue with step 8. Otherwise show the target's absolute path and every
added and retired rule, then ask to
install or skip this candidate. Explain that allow rules permit matching commands outside
the sandbox without a prompt, subject to other policy restrictions. They
cover commits, pushes, review creation and merging, CI reruns,
review labels and queue processing
for every session that uses this Codex home.

After approval, create the target's parent directory if needed and copy
the reviewed candidate:

```sh
cp TEMP TARGET
```

The copy preserves an existing file's permissions. Nothing here
pre-approves the copy. If the client refuses it, report the refusal and
give the exact command for the user to run. Never report an uncompleted
copy as installed.

After a successful copy, run the merger and comparison again: the diff
must be empty. Validate `TARGET` with the same `codex execpolicy check`
commands and report their decisions. Tell the user to restart Codex to load
the rules.

## 8. Report

Run `gw check config --json` again and report each check that changed. Name
the file this run wrote and the lines it gained. Repeat the commands from
step 1 that are still the user's to run.
