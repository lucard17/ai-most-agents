#!/usr/bin/env bash
# Install the Workbench panel as systemd user services. Idempotent: run it again after `git pull`.
# Usage: deploy/install.sh [--nginx <dir>] [--no-start]
#   --nginx <dir>  also render the nginx site files (agents.localhost, usage.localhost) into <dir> and print how to include them
#   --no-start     write the units and enable them, but do not start anything
#   --no-tmux-conf do not add the Ctrl+Z guard (deploy/tmux.conf) to ~/.tmux.conf
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
NGINX_DIR=""; START=1; TMUXCONF=1

while [ $# -gt 0 ]; do
  case "$1" in
    --nginx) [ $# -ge 2 ] || { echo "install: --nginx needs a directory" >&2; exit 2; }; NGINX_DIR="$2"; shift 2 ;;
    --no-start) START=0; shift ;;
    --no-tmux-conf) TMUXCONF=0; shift ;;
    -h|--help) sed -n '2,6p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "install: unknown argument $1" >&2; exit 2 ;;
  esac
done

need() {  # need <program> <how to get it>
  command -v "$1" >/dev/null 2>&1 || { echo "install: '$1' not found in PATH. $2" >&2; MISSING=1; }
}
MISSING=0
need python3 "Install it: sudo apt install python3"
need tmux "Install it: sudo apt install tmux"
need ttyd "Install it: sudo apt install ttyd (or a release from https://github.com/tsl0922/ttyd/releases, put it in PATH)"
need systemctl "This installer needs systemd (user services)."
[ "$MISSING" = 0 ] || exit 1

PYTHON="$(command -v python3)"; TTYD="$(command -v ttyd)"; TMUX="$(command -v tmux)"

render() {  # render <template> <target>
  local text; text="$(<"$1")"
  text="${text//@REPO@/$REPO}"; text="${text//@PYTHON@/$PYTHON}"; text="${text//@TTYD@/$TTYD}"; text="${text//@TMUX@/$TMUX}"; text="${text//@WAYLAND_DISPLAY@/${WAYLAND_DISPLAY:-wayland-0}}"; text="${text//@DISPLAY@/${DISPLAY:-:0}}"
  printf '%s\n' "$text" > "$2"
}

mkdir -p "$UNITS"
for u in tmux-agents ttyd-agents agents-web aia-dashboard; do
  render "$REPO/deploy/systemd/$u.service" "$UNITS/$u.service"
  echo "wrote $UNITS/$u.service"
done
systemctl --user daemon-reload

if [ "$START" = 1 ]; then
  # a tmux session `agents` started by hand would make the unit fail on "duplicate session": leave it alone
  if systemctl --user is-active --quiet tmux-agents || ! tmux has-session -t =agents 2>/dev/null; then
    systemctl --user enable --now tmux-agents
  else
    systemctl --user enable tmux-agents
    echo "install: tmux session 'agents' already runs outside the unit; tmux-agents is enabled but not started now" >&2
  fi
  systemctl --user enable --now ttyd-agents agents-web aia-dashboard
  # ttyd and the panel are restarted so that a re-run picks up a changed unit
  systemctl --user try-restart ttyd-agents agents-web aia-dashboard
else
  systemctl --user enable tmux-agents ttyd-agents agents-web aia-dashboard
fi

if [ "$TMUXCONF" = 1 ]; then "$REPO/deploy/install-tmux-conf.sh"; fi

if [ -n "$NGINX_DIR" ]; then
  mkdir -p "$NGINX_DIR"
  cp "$REPO/deploy/nginx/agents-web.conf" "$REPO/deploy/nginx/usage.conf" "$NGINX_DIR/"
  echo "wrote $NGINX_DIR/agents-web.conf and usage.conf"
  echo "  include them in nginx (e.g. 'include $NGINX_DIR/*.conf;' inside http {}), then: sudo nginx -t && sudo nginx -s reload"
fi

cat <<EOF

Done. Next steps:
  1. Put the engine on PATH:  ln -sf "$REPO/bin/aia" ~/.local/bin/aia
  2. Start an agent:          aia up <name>
  3. Open the panel:          http://127.0.0.1:8767
EOF
if [ -z "$NGINX_DIR" ]; then
  cat <<EOF

Note: without nginx the panel opens and lists sessions, but the live terminals (/term/) and the
"Расходы" section (usage.localhost) do not work: they need the nginx site files. Add them with
  deploy/install.sh --nginx <dir>      (then include <dir> in nginx and open http://agents.localhost)
EOF
fi
