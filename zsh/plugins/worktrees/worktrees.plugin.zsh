# gw changes the caller's directory; each shortcut calls gw with fixed words.
#
# $PATH is the package's business. `uv tool install` puts gw in
# ~/.local/bin; nothing here adds a directory to it.

0="${${ZERO:-${0:#$ZSH_ARGZERO}}:-${(%):-%N}}"
0="${${(M)0:#/*}:-$PWD/$0}"

fpath+=("${0:h}/functions" "${0:h}/completions")
# +X loads each body now: a shell copied with `typeset -f`, such as the
# snapshot Claude Code runs commands in, keeps bodies but not fpath.
autoload -Uz +X gw gwa gwbc gwbp gwbs gwff gwh gwl gwm gwp 'gwp!' gwpa 'gwpa!' gwpu gwq gwqa gwqd gwql gwqrun gwr 'gwr!' 'gwrk!' gws

# The release this plugin came from, which `gw --help` and `gw version` compare
# with their own. Exported, because the environment is all a binary can see
# of the shell that started it.
export WORKTREES_PLUGIN_VERSION=0.29.0
