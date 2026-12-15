#!/usr/bin/env bash
# Copy the secrets named in /etc/aia-bot/secrets.conf from /run/secrets (read-only mount) to /run/aia-secrets:
# a root-created directory (711: nobody can list it), every file mode 400 owned by the service user that needs it.
# Line: <file> <owner> [optional]   ('#' comments). A missing or empty file without "optional" is an error (the container exits);
# with "optional" it is skipped (and the services that name it, `name?file`, stay off). A file name is a plain name: no '/', no leading '.'.
# One owner for the whole bridge: the chat bridge, its dispatcher and the session run as the same user (see install-bridge.sh).
set -euo pipefail
conf=${AIA_BOT_SECRETS_CONF:-/etc/aia-bot/secrets.conf}
src=${AIA_BOT_SECRETS_SRC:-/run/secrets}
dst=${AIA_BOT_SECRETS_DST:-/run/aia-secrets}
rm -rf "$dst"; mkdir -p "$dst"; chown root:root "$dst"; chmod 711 "$dst"
[ -f "$conf" ] || { echo "install-secrets: no $conf, no secrets installed" >&2; exit 0; }
rc=0
while read -r file owner opt rest; do
  case "$file" in ''|'#'*) continue ;; esac
  case "$file" in */*|.*) echo "install-secrets: bad file name '$file'" >&2; rc=1; continue ;; esac
  [ -n "$owner" ] && id "$owner" >/dev/null 2>&1 || { echo "install-secrets: unknown owner for '$file'" >&2; rc=1; continue; }
  if [ ! -f "$src/$file" ] || [ ! -s "$src/$file" ]; then
    [ "$opt" = optional ] && continue
    echo "install-secrets: required secret '$file' is missing or empty in $src" >&2; rc=1; continue
  fi
  install -m 400 -o "$owner" -g "$(id -gn "$owner")" "$src/$file" "$dst/$file"
done < "$conf"
exit "$rc"
