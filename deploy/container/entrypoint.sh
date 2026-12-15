#!/usr/bin/env bash
# Container entry (under tini), as root: settings -> firewall (fail closed) -> secrets -> data dirs -> command.
#   entrypoint.sh supervise            run the services (default)
#   entrypoint.sh exec <command...>    one-shot: run the command as the agent, with the DeepSeek key, then exit with its status
#   entrypoint.sh selftest             prove the firewall and exit
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
[ "$(id -u)" = 0 ] || { echo "entrypoint: must start as root (it drops privileges itself)" >&2; exit 2; }
mode=${1:-supervise}; [ $# -gt 0 ] && shift

"$here/install-settings.sh"
"$here/init-firewall.sh" apply
export AIA_BOT_FIREWALL_LOOP=1
"$here/install-secrets.sh"

# data volumes: the agent owns its home and the tmux socket directory
for d in /home/agent /var/lib/aia; do
  [ -d "$d" ] || continue
  [ "$(stat -c %u "$d")" = 1000 ] || chown -R 1000:1000 "$d"
done
chmod 750 /var/lib/aia 2>/dev/null || true

case "$mode" in
  supervise) exec "$here/supervise.sh" ;;
  selftest)  exec "$here/init-firewall.sh" --selftest ;;
  exec)      [ $# -gt 0 ] || { echo "entrypoint: exec needs a command" >&2; exit 2; }
             exec "$here/run-as.sh" --secret DEEPSEEK_API_KEY=deepseek-key agent -- "$@" ;;
  *) echo "entrypoint: unknown mode '$mode' (supervise | exec <cmd> | selftest)" >&2; exit 2 ;;
esac
