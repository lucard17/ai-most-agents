#!/usr/bin/env bash
# Write the managed settings (root-owned, 644: the agent cannot edit them) for the permission mode.
# Mode: $AIA_BOT_PERMISSIONS, else the build-time default. bypass | dontAsk.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mode=${AIA_BOT_PERMISSIONS:-$(cat "$here/default-permissions" 2>/dev/null || echo bypass)}
dest=${AIA_BOT_SETTINGS_DIR:-/etc/claude-code}
case "$mode" in
  bypass)  filter='.' ;;
  dontAsk) filter='.permissions = {defaultMode: "dontAsk", allow: ["Read", "Glob", "Grep", "Edit", "Write", "Bash"], deny: ["WebFetch", "WebSearch"]}' ;;
  *) echo "install-settings: AIA_BOT_PERMISSIONS must be bypass or dontAsk, got '$mode'" >&2; exit 2 ;;
esac
mkdir -p "$dest"
tmp=$(mktemp "$dest/.managed.XXXXXX")
jq "$filter" "$here/managed-settings.json" > "$tmp"
chown root:root "$tmp"; chmod 644 "$tmp"
mv -f "$tmp" "$dest/managed-settings.json"
chmod 755 "$dest"
echo "install-settings: permission mode $mode" >&2
