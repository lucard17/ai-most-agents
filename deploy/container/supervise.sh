#!/usr/bin/env bash
# Run the services of /etc/aia-bot/services.conf (default: /opt/aia-bot/services.default.conf) and restart each one when it
# exits, with a growing pause (1 s, 2 s, 4 s ... up to $AIA_BOT_BACKOFF_MAX, 60 by default; a run longer than 60 s resets it).
# Line: name[?secret-file] user command...   ('#' comments). "?secret-file": run only when /run/aia-secrets/<file> exists.
# Each service runs through run-as.sh: its user, a clean environment. SIGTERM stops everything.
set -uo pipefail
conf=${AIA_BOT_SERVICES:-/etc/aia-bot/services.conf}
[ -f "$conf" ] || conf=${AIA_BOT_SERVICES_DEFAULT:-/opt/aia-bot/services.default.conf}
sdir=${AIA_BOT_SECRETS_DST:-/run/aia-secrets}
here=$(cd "$(dirname "$0")" && pwd)
bmax=${AIA_BOT_BACKOFF_MAX:-60}
pids=()

stop() { trap - TERM INT; kill "${pids[@]}" 2>/dev/null; wait 2>/dev/null; exit 0; }
trap stop TERM INT

log() { echo "supervise: $*" >&2; }

loop() {   # name user command
  local name=$1 user=$2 cmd=$3 pause=1 t0 rc
  while :; do
    t0=$SECONDS
    log "start $name as $user"
    "$here/run-as.sh" "$user" -- bash -c "$cmd" & wait $!; rc=$?
    [ $((SECONDS - t0)) -gt 60 ] && pause=1
    log "$name exited with status $rc, restart in ${pause}s"
    sleep "$pause" & wait $!
    pause=$((pause * 2)); [ "$pause" -gt "$bmax" ] && pause=$bmax
  done
}

n=0
while read -r head user cmd; do
  case "$head" in ''|'#'*) continue ;; esac
  name=${head%%\?*}; need=""
  case "$head" in *\?*) need=${head#*\?} ;; esac
  [ -n "$user" ] && [ -n "$cmd" ] || { log "bad line for '$head', skipped"; continue; }
  if [ -n "$need" ] && [ ! -e "$sdir/$need" ]; then log "$name disabled: no secret $need"; continue; fi
  loop "$name" "$user" "$cmd" & pids+=($!); n=$((n + 1))
done < "$conf"
[ "$n" -gt 0 ] || { log "no services in $conf"; exit 1; }

if [ "${AIA_BOT_FIREWALL_LOOP:-}" = 1 ]; then
  "$here/init-firewall.sh" --loop & pids+=($!)
fi
wait
