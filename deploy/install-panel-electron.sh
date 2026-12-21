#!/usr/bin/env bash
# Install the Workbench panel as a desktop app: the Electron shell (panel/electron/) around http://agents.localhost/.
# Usage: deploy/install-panel-electron.sh [--check] [--autostart] [--remove]
#   (default)    npm install in panel/electron, write ~/.local/bin/aia-panel and the .desktop entry
#   --check      run the shell in smoke mode (loads the panel URL, prints one JSON line, quits)
#   --autostart  also write ~/.config/autostart/ai-most-agents-panel.desktop (starts hidden in the tray at login)
#   --remove     remove the wrapper, the .desktop entry and the autostart file (panel/electron/node_modules stays)
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
APP="ai-most-agents-panel"
APP_DIR="$REPO/panel/electron"
ELECTRON="$APP_DIR/node_modules/electron/dist/electron"
BIN="${HOME}/.local/bin"
WRAPPER="$BIN/aia-panel"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
CHECK=0; AUTOSTART_WANT=0; REMOVE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --check) CHECK=1; shift ;;
    --autostart) AUTOSTART_WANT=1; shift ;;
    --remove) REMOVE=1; shift ;;
    -h|--help) sed -n '2,7p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "install-panel-electron: unknown argument $1" >&2; exit 2 ;;
  esac
done

render_desktop() {  # render_desktop <exec> <target>
  local text; text="$(<"$APP_DIR/$APP.desktop.in")"
  text="${text//@EXEC@/$1}"; text="${text//@ICON@/$APP_DIR/assets/icon.png}"
  printf '%s\n' "$text" > "$2"
}

if [ "$REMOVE" = 1 ]; then
  rm -f "$WRAPPER" "$APPS/$APP.desktop" "$AUTOSTART/$APP.desktop"
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" >/dev/null 2>&1 || true
  echo "removed $WRAPPER, $APPS/$APP.desktop (and the autostart entry if any)"
  exit 0
fi

if [ "$CHECK" = 1 ]; then
  [ -x "$ELECTRON" ] || { echo "install-panel-electron: Electron is not installed — run $0 first" >&2; exit 1; }
  [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || { echo "install-panel-electron: no display (DISPLAY/WAYLAND_DISPLAY) for the smoke run" >&2; exit 1; }
  # its own user-data dir: the smoke run must not collide with a running app (single-instance lock) or touch its state
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  run=( "$ELECTRON" )
  [ "$(stat -c '%u:%a' "$APP_DIR/node_modules/electron/dist/chrome-sandbox" 2>/dev/null)" = "0:4755" ] || run+=( --no-sandbox )
  [ -n "${DISPLAY:-}" ] && run+=( --ozone-platform=x11 )
  run+=( --user-data-dir="$tmp" "$APP_DIR" )
  out="$(AIA_PANEL_SMOKE=1 timeout 30 "${run[@]}" 2>/dev/null | grep '"smoke":true' | head -1 || true)"
  echo "$out"
  case "$out" in
    *'"title":"Workbench"'*) exit 0 ;;
    *) echo "install-panel-electron: smoke failed — is the panel up (systemctl --user status agents-web)?" >&2; exit 1 ;;
  esac
fi

command -v npm >/dev/null 2>&1 || { echo "install-panel-electron: npm not found in PATH (install Node.js)" >&2; exit 1; }
if [ ! -x "$ELECTRON" ] || [ "$APP_DIR/package.json" -nt "$APP_DIR/package-lock.json" ] 2>/dev/null; then
  echo "installing Electron into $APP_DIR ..."
  (cd "$APP_DIR" && npm install --no-audit --no-fund)
fi
# Electron 45 ships no postinstall script: the binary under dist/ is fetched by node_modules/electron/install.js
[ -x "$ELECTRON" ] || (cd "$APP_DIR" && node node_modules/electron/install.js)
[ -x "$ELECTRON" ] || { echo "install-panel-electron: $ELECTRON is missing after npm install" >&2; exit 1; }

mkdir -p "$BIN" "$APPS"
cat > "$WRAPPER" <<EOF
#!/bin/sh
# Workbench panel as a desktop app (Electron shell; deploy/install-panel-electron.sh writes this file).
# Chromium's SUID sandbox helper (chrome-sandbox) must be root-owned and setuid: after
#   sudo chown root:root "$APP_DIR/node_modules/electron/dist/chrome-sandbox" && sudo chmod 4755 <same>
# the shell runs with the Chromium sandbox. Without it (fresh npm install, another machine) Ubuntu's AppArmor
# refuses the unprivileged user namespace sandbox, so fall back to --no-sandbox (the shell loads only the local panel).
SB="$APP_DIR/node_modules/electron/dist/chrome-sandbox"
if [ "\$(stat -c '%u:%a' "\$SB" 2>/dev/null)" = "0:4755" ]; then SANDBOX=""; else SANDBOX="--no-sandbox"; fi
# --ozone-platform=x11 when X is available (XWayland): Electron 45 otherwise takes native Wayland, where the window
# has no X class for the .desktop entry and the global hotkey has no X grab.
if [ -n "\${DISPLAY:-}" ]; then PLAT="--ozone-platform=x11"; else PLAT=""; fi
exec "$ELECTRON" \$SANDBOX \$PLAT "$APP_DIR" "\$@"
EOF
chmod +x "$WRAPPER"
render_desktop "$WRAPPER" "$APPS/$APP.desktop"
if [ "$AUTOSTART_WANT" = 1 ]; then
  mkdir -p "$AUTOSTART"
  render_desktop "$WRAPPER --hidden" "$AUTOSTART/$APP.desktop"
  echo "wrote $AUTOSTART/$APP.desktop (starts hidden in the tray)"
fi
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS" >/dev/null 2>&1 || true

SB="$APP_DIR/node_modules/electron/dist/chrome-sandbox"
if [ "$(stat -c '%u:%a' "$SB" 2>/dev/null)" = "0:4755" ]; then
  SANDBOX_MSG="on (chrome-sandbox is root setuid)"
else
  SANDBOX_MSG="off (--no-sandbox); to enable the Chromium sandbox run once:
               sudo chown root:root \"$SB\" && sudo chmod 4755 \"$SB\""
fi

cat <<EOF
Done.
  app entry:   $APPS/$APP.desktop  ("Agents Panel" / «Панель агентов» in the app grid)
  wrapper:     $WRAPPER
  check:       $0 --check
  tray:        the window closes to the tray; «Выход» in its menu quits
  global keys: Ctrl+Shift+P (anywhere) / Ctrl+Alt+P show the window and open the quick-access palette
  sandbox:     Chromium sandbox $SANDBOX_MSG
EOF
