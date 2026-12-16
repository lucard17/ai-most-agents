#!/usr/bin/env bash
# The "agent" service: a tmux session "agents" on a socket in a volume (default /var/lib/aia/tmux.sock), one window named after
# the role, running `claude-deepseek --agent <role> -n <role>`. The DeepSeek key goes ONLY into that command (run-as.sh),
# not into the tmux server. Exits when claude exits (the supervisor restarts it), after printing the last pane lines.
#   AIA_BOT_ROLE              role name (required)
#   AIA_BOT_CLAUDE_ARGS       extra arguments for claude
#   AIA_BOT_TMUX_SOCKET       socket path
#   AIA_BOT_WORKDIR           start directory of the session (default ~/work)
#   AIA_BOT_PANE_GRACE        seconds the pane may stay without a claude process before the session counts as exited (default 90)
# The pane runs `bash -c 'claude-deepseek ...; exec bash'`: a shell stays in the pane after claude exits, which is what
# `aia restart` (/self-restart) needs - it types /exit, then the return command (`--resume <id>`) into that shell. With a
# plain claude command the pane would die with the session and the supervisor would start a NEW conversation.
set -euo pipefail
role=${AIA_BOT_ROLE:?AIA_BOT_ROLE is not set}
sock=${AIA_BOT_TMUX_SOCKET:-/var/lib/aia/tmux.sock}
session=agents
case "$role" in *[!A-Za-z0-9_-]*|'') echo "agent-session: bad role name" >&2; exit 2 ;; esac
T() { tmux -S "$sock" "$@"; }

export AIMOST_ROLE=${AIMOST_ROLE:-$role}   # the role the bridge knows this session by (its hooks and `aimost post` read it)
mkdir -p "$HOME/work"
workdir=${AIA_BOT_WORKDIR:-$HOME/work}   # e.g. the read-only workspace tree; the role writes only in its volumes
[ -d "$workdir" ] || workdir=$HOME/work
# first start: skip the interactive onboarding of Claude Code (theme, bypass-mode notice)
[ -f "$HOME/.claude.json" ] || printf '{"hasCompletedOnboarding":true}\n' > "$HOME/.claude.json"
# the folder trust dialog ("Is this a project you trust?") would stop the session at its first prompt: the start directory is trusted
# by the operator's choice of workdir, so mark it (a merge: the rest of the file stays)
cfgf=$HOME/.claude.json; tmpf=$(mktemp "$HOME/.claude.json.XXXXXX")
if jq --arg d "$workdir" '.hasCompletedOnboarding = true | .projects[$d].hasTrustDialogAccepted = true' "$cfgf" > "$tmpf" 2>/dev/null; then
  mv -f "$tmpf" "$cfgf"
else
  rm -f "$tmpf"; jq -n --arg d "$workdir" '{hasCompletedOnboarding: true, projects: {($d): {hasTrustDialogAccepted: true}}}' > "$cfgf"
fi
mkdir -p "$HOME/.claude"
strict=$(jq -r '.allowManagedPermissionRulesOnly // false' /etc/claude-code/managed-settings.json 2>/dev/null || echo false)
[ "$strict" = true ] || [ -f "$HOME/.claude/settings.json" ] || printf '{"skipDangerousModePermissionPrompt":true}\n' > "$HOME/.claude/settings.json"

T kill-server 2>/dev/null || true; rm -f "$sock"
plugin=; [ -d /opt/aimost-plugin ] && plugin="--plugin-dir /opt/aimost-plugin"   # the bridge's commands (/inbox, /ai-most:inbox); its hooks are managed settings
[ -d /opt/aia-plugin ] && plugin="$plugin --plugin-dir /opt/aia-plugin"   # the aia skills (/self-compact, /wake-up, ...); its hooks are managed settings too
inner='claude-deepseek "$@"; exec bash'
cmd="/opt/aia-bot/run-as.sh --secret DEEPSEEK_API_KEY=deepseek-key --cd $workdir $(id -un) -- bash -c '$inner' aia-pane --agent $role -n $role $plugin ${AIA_BOT_CLAUDE_ARGS:-}"
T new-session -d -s "$session" -n "$role" -c "$workdir" -x 200 -y 50 "$cmd"
T set-option -t "$session" remain-on-exit on
chmod 660 "$sock" 2>/dev/null || true
trap 'T kill-server 2>/dev/null' TERM INT

# is there a claude process below the pane's shell? (the shell stays after claude exits, see above)
has_claude() {
  ps -e -o pid=,ppid=,comm= | awk -v root="$1" '{ pp[$1] = $2; c[$1] = $3 }
    END { for (p in c) if (c[p] == "claude") { q = p; while (q > 1) { if (q == root) exit 0; q = pp[q] } } exit 1 }'
}
grace=${AIA_BOT_PANE_GRACE:-90}; seen=$SECONDS

while :; do
  dead=$(T list-panes -t "$session:$role" -F '#{pane_dead}' 2>/dev/null) || { echo "agent-session: session is gone" >&2; exit 1; }
  if [ "$dead" = 1 ]; then
    st=$(T list-panes -t "$session:$role" -F '#{pane_dead_status}')
    echo "agent-session: $role exited with status $st; last lines:" >&2
    T capture-pane -p -t "$session:$role" | sed '/^[[:space:]]*$/d' | tail -15 >&2 || true
    T kill-server 2>/dev/null || true
    exit "${st:-1}"
  fi
  ppid=$(T list-panes -t "$session:$role" -F '#{pane_pid}' 2>/dev/null | head -1)
  if [ -n "$ppid" ] && has_claude "$ppid"; then seen=$SECONDS
  elif [ $((SECONDS - seen)) -gt "$grace" ]; then
    echo "agent-session: no claude process in the pane of $role for ${grace}s; last lines:" >&2
    T capture-pane -p -t "$session:$role" | sed '/^[[:space:]]*$/d' | tail -15 >&2 || true
    T kill-server 2>/dev/null || true
    exit 1
  fi
  sleep 2 & wait $!
done
