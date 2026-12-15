#!/usr/bin/env bash
# Remove the panel's systemd user services (stops them, deletes the unit files). Idempotent.
# It does not touch your sessions' state, the config, nginx files you copied, or the ttyd/tmux packages.
# Note: stopping tmux-agents kills the tmux server and with it every agent window in session 'agents'.
# Usage: deploy/uninstall.sh [--keep-tmux]   (--keep-tmux leaves the tmux-agents unit, and so the running agents, alone)
set -euo pipefail

UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
NAMES=(agents-web ttyd-agents aia-dashboard tmux-agents)
case "${1:-}" in
  "") ;;
  --keep-tmux) NAMES=(agents-web ttyd-agents aia-dashboard) ;;
  -h|--help) sed -n '2,5p' "${BASH_SOURCE[0]}"; exit 0 ;;
  *) echo "uninstall: unknown argument $1" >&2; exit 2 ;;
esac

for u in "${NAMES[@]}"; do
  systemctl --user disable --now "$u.service" 2>/dev/null || true
  rm -f "$UNITS/$u.service"
  echo "removed $u"
done
systemctl --user daemon-reload
"$(dirname "${BASH_SOURCE[0]}")/install-tmux-conf.sh" --remove
echo "nginx: remove the copied agents-web.conf / usage.conf yourself and reload nginx."
