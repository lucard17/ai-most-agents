#!/usr/bin/env bash
# Include deploy/tmux.conf from ~/.tmux.conf (one marked line, no duplicate) and load it into a running tmux server.
# Usage: deploy/install-tmux-conf.sh [--remove]    ($TMUX_CONF overrides ~/.tmux.conf)
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
CONF="${TMUX_CONF:-$HOME/.tmux.conf}"
MARK="# ai-most-agents: Ctrl+Z guard"
LINE="source-file -q $REPO/deploy/tmux.conf  $MARK"

if [ "${1:-}" = "--remove" ]; then
  [ -f "$CONF" ] && grep -qF "$MARK" "$CONF" && { grep -vF "$MARK" "$CONF" > "$CONF.new" || true; mv "$CONF.new" "$CONF"; echo "removed the Ctrl+Z guard from $CONF"; }
  exit 0
fi
touch "$CONF"
if grep -qF "$MARK" "$CONF"; then
  # a moved checkout: rewrite the path, keep one line
  grep -vF "$MARK" "$CONF" > "$CONF.new" || true; printf '%s\n' "$LINE" >> "$CONF.new"; mv "$CONF.new" "$CONF"
else
  printf '%s\n' "$LINE" >> "$CONF"
fi
echo "tmux: $CONF includes $REPO/deploy/tmux.conf"
if [ -z "${TMUX_CONF:-}" ] && tmux list-sessions >/dev/null 2>&1; then tmux source-file "$REPO/deploy/tmux.conf" && echo "tmux: guard loaded into the running server"; fi
