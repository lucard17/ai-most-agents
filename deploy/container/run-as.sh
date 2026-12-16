#!/usr/bin/env bash
# run-as.sh [--secret VAR=file]... [--cd <dir>] <user> -- <command...>
# Run a command as <user> in a CLEAN environment: PATH, HOME, TERM, LANG, the provider variables and the names listed in
# /etc/aia-bot/pass-env (and TMUX, TMUX_PANE when the command runs in a tmux pane: aia types into its own pane) - nothing else of the caller's environment. --secret puts /run/aia-secrets/<file> into VAR for
# this command only. From root it drops to the user (no new privileges, empty capability set); from the user itself it
# only cleans the environment.
set -euo pipefail
secrets=(); startdir=
while :; do
  case "${1:-}" in
    --secret) secrets+=("$2"); shift 2 ;;
    --cd) startdir=$2; shift 2 ;;   # start directory of the command (default: the user's home)
    *) break ;;
  esac
done
user=${1:?usage: run-as.sh [--secret VAR=file]... <user> -- <command...>}; shift
[ "${1:-}" = -- ] && shift
[ $# -gt 0 ] || { echo "run-as: no command" >&2; exit 2; }

pw=$(getent passwd "$user") || { echo "run-as: no user $user" >&2; exit 2; }
IFS=: read -r _ _ uid gid _ home _ <<<"$pw"
sdir=${AIA_BOT_SECRETS_DST:-/run/aia-secrets}

env_args=(PATH=/opt/aia/bin:/usr/local/bin:/usr/bin:/bin "HOME=$home" "USER=$user" "TERM=${TERM:-xterm-256color}" "LANG=${LANG:-C.UTF-8}")
for v in AIA_BOT_ROLE AIA_BOT_CONNECTION AIA_BOT_WAKE_RELAUNCH AIMOST_ROLE AIMOST_STATE_DIR AIMOST_CONFIG_DIR DEEPSEEK_MODEL DEEPSEEK_SUBAGENT_MODEL DEEPSEEK_BASE_URL DEEPSEEK_NO_BYPASS CLAUDE_CODE_MAX_CONTEXT_TOKENS AIA_CONTEXT_TIERS CLAUDE_AUTOCOMPACT_PCT_OVERRIDE AIA_BOT_CLAUDE_ARGS AIA_BOT_TMUX_SOCKET AIA_BOT_WORKDIR AIA_BOT_PANE_GRACE WORKSPACE_DIR TMUX TMUX_PANE; do
  [ -n "${!v:-}" ] && env_args+=("$v=${!v}")
done
if [ -r "${AIA_BOT_PASS_ENV:-/etc/aia-bot/pass-env}" ]; then
  while read -r v _; do
    case "$v" in ''|'#'*) continue ;; esac
    case "$v" in *[!A-Za-z0-9_]*) continue ;; esac
    [ -n "${!v:-}" ] && env_args+=("$v=${!v}")
  done < "${AIA_BOT_PASS_ENV:-/etc/aia-bot/pass-env}"
fi
# strict mode (dontAsk) in the managed settings: the launcher must not add --dangerously-skip-permissions
mode=$(jq -r '.permissions.defaultMode // empty' "${AIA_BOT_SETTINGS_DIR:-/etc/claude-code}/managed-settings.json" 2>/dev/null || true)
[ "$mode" = dontAsk ] && env_args+=(DEEPSEEK_NO_BYPASS=1)

for s in "${secrets[@]}"; do
  var=${s%%=*}; file=${s#*=}
  case "$var" in ''|*[!A-Za-z0-9_]*) echo "run-as: bad variable name" >&2; exit 2 ;; esac
  case "$file" in */*|.*|'') echo "run-as: bad secret file name" >&2; exit 2 ;; esac
  # a secret goes only to the user that owns it (root could read any)
  [ "$(stat -c %U "$sdir/$file" 2>/dev/null)" = "$user" ] || { echo "run-as: secret '$file' is not owned by $user" >&2; exit 3; }
  [ -r "$sdir/$file" ] || { echo "run-as: secret '$file' is not readable for $(id -un)" >&2; exit 3; }
  env_args+=("$var=$(cat "$sdir/$file")")
done

{ [ -n "$startdir" ] && cd "$startdir"; } 2>/dev/null || cd "$home" 2>/dev/null || cd /
if [ "$(id -u)" = 0 ]; then
  exec env -i "${env_args[@]}" setpriv --reuid="$uid" --regid="$gid" --init-groups \
       --bounding-set=-all --inh-caps=-all --no-new-privs -- "$@"
fi
[ "$(id -un)" = "$user" ] || { echo "run-as: not root and not $user" >&2; exit 2; }
exec env -i "${env_args[@]}" "$@"
