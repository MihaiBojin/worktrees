# Flags as `gw <command> --help` lists them, and candidates from the CLI.
# A shortcut such as gwa wraps `gw add`, so fish completes it from these.

# `__worktrees_on add a` holds on `gw add ...` and `gw a ...`.
function __worktrees_on
    set -l tokens (commandline -opc)
    contains -- "$tokens[2]" $argv
end

# `__worktrees_on_branch status` holds on `gw branch status ...`.
function __worktrees_on_branch
    set -l tokens (commandline -opc)
    test "$tokens[2]" = branch; and test "$tokens[3]" = "$argv[1]"
end

# `__worktrees_on_check ci` holds on `gw check ci ...`.
function __worktrees_on_check
    set -l tokens (commandline -opc)
    test "$tokens[2]" = check; and test "$tokens[3]" = "$argv[1]"
end

function __worktrees_on_q
    set -l tokens (commandline -opc)
    test "$tokens[2]" = q; and contains -- "$tokens[3]" $argv
end

complete -c gw -n '__worktrees_on q; and test (count (commandline -opc)) -eq 2' -a '(command gw q --complete)'
complete -c gw -n '__worktrees_on q; and test (count (commandline -opc)) -eq 2' -s h -l help -d 'show the help and exit'
complete -c gw -n '__worktrees_on_q repos; and test (count (commandline -opc)) -eq 3' -a 'allow disallow list'
complete -c gw -n '__worktrees_on_q scope' -l mine -d 'discover my open reviews'
complete -c gw -n '__worktrees_on_q scope' -l host -x -d 'host for discovery'
complete -c gw -n '__worktrees_on_q scope' -l json -d 'print a JSON report'
complete -c gw -n '__worktrees_on_q scope' -s h -l help -d 'show the help and exit'
complete -c gw -n '__worktrees_on_q repos' -l json -d 'print a JSON report'
complete -c gw -n '__worktrees_on_q repos' -s h -l help -d 'show the help and exit'
complete -c gw -n '__worktrees_on_q label' -s a -l all -d 'all open reviews'
complete -c gw -n '__worktrees_on_q label' -l queued -d 'add worktrees:queued'
complete -c gw -n '__worktrees_on_q label' -l donotqueue -d 'add worktrees:donotqueue'
complete -c gw -n '__worktrees_on_q label' -l donotmerge -d 'add worktrees:donotmerge'
complete -c gw -n '__worktrees_on_q label' -l shipit -d 'add worktrees:shipit'
complete -c gw -n '__worktrees_on_q label' -l askahuman -d 'add worktrees:askahuman'
complete -c gw -n '__worktrees_on_q label' -l json -d 'print a JSON report'
complete -c gw -n '__worktrees_on_q label' -s h -l help -d 'show the help and exit'
complete -c gw -n '__worktrees_on_q run merge' -l repo -x -d 'limit to one allowed repository'
complete -c gw -n '__worktrees_on_q run merge' -l every -x -d 'repeat after a duration such as 30s, 5m or 1h'
complete -c gw -n '__worktrees_on_q run merge' -l watch -x -d 'repeat after this many seconds'
complete -c gw -n '__worktrees_on_q run merge' -l json -d 'print a JSON report'
complete -c gw -n '__worktrees_on_q run merge' -s h -l help -d 'show the help and exit'

complete -c gw -f
complete -c gw -n 'test (count (commandline -opc)) -eq 1' -a '(command gw --complete)'
complete -c gw -n 'test (count (commandline -opc)) -eq 1' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on sync' -l json -d 'sync state as data'
complete -c gw -n '__worktrees_on sync' -s q -l quiet -d 'omit the summary'
complete -c gw -n '__worktrees_on sync' -s v -l verbose -d 'print every command'
complete -c gw -n '__worktrees_on sync' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on aliases' -s h -l help -d 'show the help and exit'
complete -c gw -n '__worktrees_on version v' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on prune p' -l table -d 'assess without prompting; uncoloured table'
complete -c gw -n '__worktrees_on prune p' -l only -x -a 'remove keep' -d 'filter assessment; rejects --yes'
complete -c gw -n '__worktrees_on prune p' -s y -l yes -d 'approve removal, including with --json or --table'
complete -c gw -n '__worktrees_on prune p' -l delete -x -a 'empty stashes closed reflog stale-lock all' -d 'permit deletion categories; repeat to combine'
complete -c gw -n '__worktrees_on prune p' -l json -d 'assess as JSON; --yes approves removal'
complete -c gw -n '__worktrees_on prune p' -s q -l quiet -d 'verdicts only'
complete -c gw -n '__worktrees_on prune p' -s v -l verbose -d 'print every git command'
complete -c gw -n '__worktrees_on prune p' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on prune p' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on add a' -s y -l yes -d 'start a branch only the remote has from its copy without asking'
complete -c gw -n '__worktrees_on add a' -l json -d 'the result as data'
complete -c gw -n '__worktrees_on add a' -s q -l quiet -d 'the path alone'
complete -c gw -n '__worktrees_on add a' -s v -l verbose -d 'print every git command'
complete -c gw -n '__worktrees_on add a' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on add a' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on list l' -a '(command gw list --complete)'
complete -c gw -n '__worktrees_on list l' -l table -d 'print them all and pick none'
complete -c gw -n '__worktrees_on list l' -l json -d 'the result as data'
complete -c gw -n '__worktrees_on list l' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on list l' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on select-main main m' -l json -d 'the result as data'
complete -c gw -n '__worktrees_on select-main main m' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on select-main main m' -s h -l help -d 'show the help and exit'

# `gw remove --complete` prints the worktrees remove can reach, which is not
# list's list: the main checkout is never one.
complete -c gw -n '__worktrees_on remove rm' -a '(command gw remove --complete)'
complete -c gw -n '__worktrees_on remove rm' -l keep-branch -d 'retain the branch and its stashes'
complete -c gw -n '__worktrees_on remove rm' -l delete -x -a 'empty stashes closed reflog stale-lock all' -d 'permit deletion categories; repeat to combine'
complete -c gw -n '__worktrees_on remove rm' -l table -d 'assess without prompting; uncoloured table'
complete -c gw -n '__worktrees_on remove rm' -s y -l yes -d 'approve removal, including with --json or --table'
complete -c gw -n '__worktrees_on remove rm' -l json -d 'assess as JSON; --yes approves removal'
complete -c gw -n '__worktrees_on remove rm' -s q -l quiet -d 'verdicts only'
complete -c gw -n '__worktrees_on remove rm' -s v -l verbose -d 'print every git command'
complete -c gw -n '__worktrees_on remove rm' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on remove rm' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on fast-forward ff' -l from -x -d 'start that branch from this branch or commit'
complete -c gw -n '__worktrees_on fast-forward ff' -l autostash -d 'carry uncommitted changes across'
complete -c gw -n '__worktrees_on fast-forward ff' -l continue -d 'continue the stopped rebase'
complete -c gw -n '__worktrees_on fast-forward ff' -l json -d 'the result as data'
complete -c gw -n '__worktrees_on fast-forward ff' -s q -l quiet -d 'omit summaries and progress'
complete -c gw -n '__worktrees_on fast-forward ff' -s v -l verbose -d 'print every git command'
complete -c gw -n '__worktrees_on fast-forward ff' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on fast-forward ff' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on update' -l continue -d 'commit the resolved merge'
complete -c gw -n '__worktrees_on update' -l abort -d 'restore the pre-update checkout'
complete -c gw -n '__worktrees_on update' -l json -d 'the result as data'
complete -c gw -n '__worktrees_on update' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on push' -l to -x -d 'push this branch to a remote branch'
complete -c gw -n '__worktrees_on push' -l tag -x -d 'publish one existing local tag'
complete -c gw -n '__worktrees_on push' -l ff-only -d 'require a fast-forward push'
complete -c gw -n '__worktrees_on push' -l replace -d 'push over commits only the remote copy holds'
complete -c gw -n '__worktrees_on push' -l json -d 'the result as data'
complete -c gw -n '__worktrees_on push' -s q -l quiet -d 'omit the summary and progress'
complete -c gw -n '__worktrees_on push' -s v -l verbose -d 'print every git command'
complete -c gw -n '__worktrees_on push' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on push' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on check; and test (count (commandline -opc)) -eq 2' -a '(command gw check --complete)'
complete -c gw -n '__worktrees_on check; and test (count (commandline -opc)) -eq 2' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on_check ci' -l json -d 'the snapshot as data'
complete -c gw -n '__worktrees_on_check ci' -l wait -d 'read again until no check is running'
complete -c gw -n '__worktrees_on_check ci' -s v -l verbose -d 'print every forge command'
complete -c gw -n '__worktrees_on_check ci' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on ci-retry' -l commit -x -d 'watch one workflow on this commit'
complete -c gw -n '__worktrees_on ci-retry' -l workflow -x -d 'the workflow file name'
complete -c gw -n '__worktrees_on ci-retry' -l wait -d 'keep going until somebody is needed'
complete -c gw -n '__worktrees_on ci-retry' -l list -d 'print what is being watched'
complete -c gw -n '__worktrees_on ci-retry' -l json -d 'the answer as data'
complete -c gw -n '__worktrees_on ci-retry' -s v -l verbose -d 'print every forge command'
complete -c gw -n '__worktrees_on ci-retry' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on merge-ready' -l all -d 'process all open pull requests'
complete -c gw -n '__worktrees_on merge-ready' -l wait -d 'wait for this set of reviews'
complete -c gw -n '__worktrees_on merge-ready' -l watch -x -d 'repeat for all open reviews after this many seconds'
complete -c gw -n '__worktrees_on merge-ready' -l json -d 'one JSON report per pass'
complete -c gw -n '__worktrees_on merge-ready' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on merge' -l match-head-commit -x -d 'refuse unless NUMBER is still at this head commit'
complete -c gw -n '__worktrees_on merge' -l subject -x -d 'the merge commit subject'
complete -c gw -n '__worktrees_on merge' -l body-file -r -d 'read the merge commit body from FILE'
complete -c gw -n '__worktrees_on merge' -l json -d 'the merge outcome as data'
complete -c gw -n '__worktrees_on merge' -s v -l verbose -d 'print every forge command'
complete -c gw -n '__worktrees_on merge' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on stack-link' -l base -d 'print the base for a new pull request'
complete -c gw -n '__worktrees_on stack-link' -l json -d 'the stack as data'
complete -c gw -n '__worktrees_on stack-link' -s v -l verbose -d 'print every forge command'
complete -c gw -n '__worktrees_on stack-link' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on_check config' -l json -d 'every check as data'
complete -c gw -n '__worktrees_on_check config' -s v -l verbose -d 'print every forge command'
complete -c gw -n '__worktrees_on_check config' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on branch; and test (count (commandline -opc)) -eq 2' -a '(command gw branch --complete)'
complete -c gw -n '__worktrees_on branch; and test (count (commandline -opc)) -eq 2' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on_branch create' -l here -d 'start from the commit this checkout is on, without syncing'
complete -c gw -n '__worktrees_on_branch create' -l json -d 'the result as data'
complete -c gw -n '__worktrees_on_branch create' -s q -l quiet -d 'omit summaries and progress'
complete -c gw -n '__worktrees_on_branch create' -s v -l verbose -d 'print every git command'
complete -c gw -n '__worktrees_on_branch create' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on_branch create' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on_branch status' -a '(command gw branch status --complete)'
complete -c gw -n '__worktrees_on_branch status' -l only -x -a 'remove keep' -d 'show only rows with this verdict'
complete -c gw -n '__worktrees_on_branch status' -l json -d 'verdicts and evidence as data'
complete -c gw -n '__worktrees_on_branch status' -s q -l quiet -d 'omit the summary'
complete -c gw -n '__worktrees_on_branch status' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on_branch status' -s h -l help -d 'show the help and exit'

complete -c gw -n '__worktrees_on_branch prune' -a '(command gw branch prune --complete)'
complete -c gw -n '__worktrees_on_branch prune' -l all -d 'assess all local branches for deletion'
complete -c gw -n '__worktrees_on_branch prune' -l dry-run -d 'report without deleting'
complete -c gw -n '__worktrees_on_branch prune' -s y -l yes -d 'skip deletion confirmation'
complete -c gw -n '__worktrees_on_branch prune' -l delete -x -a 'empty stashes closed reflog all' -d 'permit deletion categories; repeat to combine'
complete -c gw -n '__worktrees_on_branch prune' -l json -d 'verdicts and evidence as data'
complete -c gw -n '__worktrees_on_branch prune' -s q -l quiet -d 'omit the summary'
complete -c gw -n '__worktrees_on_branch prune' -s v -l verbose -d 'print every command'
complete -c gw -n '__worktrees_on_branch prune' -l explain -d 'print every git command and exit'
complete -c gw -n '__worktrees_on_branch prune' -s h -l help -d 'show the help and exit'
