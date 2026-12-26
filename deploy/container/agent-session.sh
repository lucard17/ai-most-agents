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
sdir=${AIA_BOT_SECRETS_DST:-/run/aia-secrets}
session=agents
case "$role" in *[!A-Za-z0-9_-]*|'') echo "agent-session: bad role name" >&2; exit 2 ;; esac
T() { tmux -S "$sock" "$@"; }

# the model provider of the role: provider.conf (KEY=VALUE) / AIA_BOT_* (see install-provider.sh); deepseek is the default
pconf=${AIA_BOT_PROVIDER_CONF:-/etc/aia-bot/provider.conf}
pconf_val() {
  local key=$1 var="AIA_BOT_$1"
  if [ -n "${!var:-}" ]; then printf '%s' "${!var}"; return 0; fi
  [ -r "$pconf" ] || return 0
  awk -F= -v k="$key" '!/^[[:space:]]*#/ && $1 == k { sub(/^[^=]*=/, ""); print; exit }' "$pconf"
}
provider=$(pconf_val PROVIDER); provider=${provider:-deepseek}
case "$provider" in ''|*[!a-z0-9-]*) echo "agent-session: bad provider '$provider'" >&2; exit 2 ;; esac
if [ "$provider" = deepseek ]; then launcher=claude-deepseek; else launcher="claude-$provider"; fi
if ! command -v "$launcher" >/dev/null 2>&1; then echo "agent-session: launcher $launcher is not on PATH (did install-provider.sh run?)" >&2; exit 2; fi
echo "agent-session: provider $provider, launcher $launcher" >&2

export AIMOST_ROLE=${AIMOST_ROLE:-$role}   # the role the bridge knows this session by (its hooks and `aimost post` read it)
mkdir -p "$HOME/work"
workdir=${AIA_BOT_WORKDIR:-$HOME/work}   # e.g. the read-only workspace tree or the writable clone; the role writes only in its volumes
[ -d "$workdir" ] || workdir=$HOME/work
# first start: skip the interactive onboarding of Claude Code (theme, bypass-mode notice)
[ -f "$HOME/.claude.json" ] || printf '{"hasCompletedOnboarding":true}\n' > "$HOME/.claude.json"
# the folder trust dialog ("Is this a project you trust?") would stop the session at its first prompt: the start directory is trusted
# by the operator's choice of workdir, so mark it (a merge: the rest of the file stays). A provider with its own claude dir
# (the OAuth subscription: ~/.config/providers/<claude|claude-name>/claude) trusts the workdir in its own .claude.json too.
trust_dir() {
  local f=$1 d=$2 t
  mkdir -p "$(dirname "$f")"
  t=$(mktemp "$f.XXXXXX")
  if jq --arg d "$d" '.hasCompletedOnboarding = true | .projects[$d].hasTrustDialogAccepted = true' "$f" > "$t" 2>/dev/null; then
    mv -f "$t" "$f"
  else
    rm -f "$t"; jq -n --arg d "$d" '{hasCompletedOnboarding: true, projects: {($d): {hasTrustDialogAccepted: true}}}' > "$f"
  fi
}
trust_dir "$HOME/.claude.json" "$workdir"
case "$provider" in claude|claude-*) trust_dir "$HOME/.config/providers/$provider/claude/.claude.json" "$workdir" ;; esac
mkdir -p "$HOME/.claude"
strict=$(jq -r '.allowManagedPermissionRulesOnly // false' /etc/claude-code/managed-settings.json 2>/dev/null || echo false)
[ "$strict" = true ] || [ -f "$HOME/.claude/settings.json" ] || printf '{"skipDangerousModePermissionPrompt":true}\n' > "$HOME/.claude/settings.json"

T kill-server 2>/dev/null || true; rm -f "$sock"
plugin=; [ -d /opt/aimost-plugin ] && plugin="--plugin-dir /opt/aimost-plugin"   # the bridge's commands (/inbox, /ai-most:inbox); its hooks are managed settings
[ -d /opt/aia-plugin ] && plugin="$plugin --plugin-dir /opt/aia-plugin"   # the aia skills (/self-compact, /wake-up, ...); its hooks are managed settings too
# the playbook skill (/playbook, no hooks): only for a role that opted in (aipb.conf has AIPB=1, see install-bridge.sh)
if [ -d /opt/aipb-plugin ] && grep -qE '^[[:space:]]*AIPB=1[[:space:]]*$' "${AIA_BOT_AIPB_CONF:-/etc/aia-bot/aipb.conf}" 2>/dev/null; then plugin="$plugin --plugin-dir /opt/aipb-plugin"; fi
# the DeepSeek key goes only into the deepseek launcher; another provider keeps its key/token in its own provider folder
# (written by install-provider.sh). The role's GitLab token (glab) reaches the session when the secret file is there.
sec=(--secret DEEPSEEK_API_KEY=deepseek-key)
if [ "$provider" != deepseek ]; then sec=(); fi
if [ -r "$sdir/glab-token" ]; then sec+=(--secret GITLAB_TOKEN=glab-token); fi
# the same conversation goes on after a restart of the container: the role's last one in this directory is resumed.
# AIA_BOT_RESUME=0 - always a new one. A conversation whose resumed session ended before its first minute is named in $try
# (no_resume below) and the next start takes a new one, not a loop. A stop of the container is not such an end.
resume=; sid=; try=$HOME/.local/state/aia-bot/resume-try
if [ "${AIA_BOT_RESUME:-1}" != 0 ]; then
  cdir=; case "$provider" in claude|claude-*) cdir=$HOME/.config/providers/$provider/claude ;; esac
  sid=$(python3 /opt/aia-bot/last-session.py "$role" "$workdir" "$cdir" 2>/dev/null) || sid=
  if [ -n "$sid" ] && [ "$(cat "$try" 2>/dev/null)" = "$sid" ]; then
    echo "agent-session: conversation $sid did not come up last time, starting a new one" >&2; sid=
  fi
  if [ -n "$sid" ]; then resume="--resume $sid"; echo "agent-session: resuming conversation $sid" >&2; fi
fi
proven=
no_resume() { if [ -n "$sid" ] && [ -z "$proven" ]; then mkdir -p "$(dirname "$try")"; echo "$sid" > "$try"; fi; }
inner="$launcher \"\$@\"; exec bash"
agentdef=${AIA_BOT_AGENT:-}; agentdef=${agentdef:-$role}   # the agent definition, when it is not named as the role
case "$agentdef" in *[!A-Za-z0-9_-]*) echo "agent-session: bad AIA_BOT_AGENT" >&2; exit 2 ;; esac
cmd="/opt/aia-bot/run-as.sh ${sec[*]} --cd $workdir $(id -un) -- bash -c '$inner' aia-pane --agent $agentdef -n $role $plugin ${AIA_BOT_CLAUDE_ARGS:-} $resume"
T new-session -d -s "$session" -n "$role" -c "$workdir" -x 200 -y 50 "$cmd"
T set-option -t "$session" remain-on-exit on
# copy from the session reaches the viewer's clipboard: an OSC 52 sent by the session (Claude Code copying a selection) or by
# tmux copy mode passes up to the attached terminal (the panel's xterm, through ssh and docker exec), as on the workstation
T set -g set-clipboard on; T set -g mouse on
T set -as terminal-features ',*:RGB'   # 24-bit colour reaches the viewer (with COLORTERM of run-as.sh)
chmod 660 "$sock" 2>/dev/null || true
trap 'T kill-server 2>/dev/null' TERM INT

# is there a claude process below the pane's shell? (the shell stays after claude exits, see above)
has_claude() {
  ps -e -o pid=,ppid=,comm= | awk -v root="$1" '{ pp[$1] = $2; c[$1] = $3 }
    END { for (p in c) if (c[p] == "claude") { q = p; while (q > 1) { if (q == root) exit 0; q = pp[q] } } exit 1 }'
}
grace=${AIA_BOT_PANE_GRACE:-90}; seen=$SECONDS; began=$SECONDS

while :; do
  dead=$(T list-panes -t "$session:$role" -F '#{pane_dead}' 2>/dev/null) || { echo "agent-session: session is gone" >&2; exit 1; }
  if [ "$dead" = 1 ]; then
    st=$(T list-panes -t "$session:$role" -F '#{pane_dead_status}')
    echo "agent-session: $role exited with status $st; last lines:" >&2
    T capture-pane -p -t "$session:$role" | sed '/^[[:space:]]*$/d' | tail -15 >&2 || true
    T kill-server 2>/dev/null || true
    no_resume; exit "${st:-1}"
  fi
  ppid=$(T list-panes -t "$session:$role" -F '#{pane_pid}' 2>/dev/null | head -1)
  if [ -n "$ppid" ] && has_claude "$ppid"; then
    seen=$SECONDS; [ $((SECONDS - began)) -lt 60 ] || proven=1
  elif [ $((SECONDS - seen)) -gt "$grace" ]; then
    echo "agent-session: no claude process in the pane of $role for ${grace}s; last lines:" >&2
    T capture-pane -p -t "$session:$role" | sed '/^[[:space:]]*$/d' | tail -15 >&2 || true
    T kill-server 2>/dev/null || true
    no_resume; exit 1
  fi
  sleep 2 & wait $!
done
