#!/usr/bin/env bash
# Container entry (under tini), as root: settings -> firewall (fail closed) -> secrets -> workspace -> data dirs -> command.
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

# workspace layer: a tree from git (AIA_BOT_WORKSPACE_SYNC=1) or baked into the image; with a marker set, it must be there
if [ "${AIA_BOT_WORKSPACE_SYNC:-}" = 1 ]; then
  "$here/workspace-sync.sh" sync
  if [ "${WORKSPACE_FIREWALL_CLOSE_AFTER_SYNC:-}" = 1 ]; then   # the git host is not needed any more: drop it from the allowed set
    touch "${AIA_BOT_WORKSPACE_CLOSED:-/run/aia-workspace-closed}"
    "$here/init-firewall.sh" --refresh
  fi
elif [ -n "${WORKSPACE_MARKER:-}" ]; then
  "$here/workspace-sync.sh" --check
fi

# data volumes: the agent owns its home and the tmux socket directory
for d in /home/agent /var/lib/aia /var/lib/aimost; do
  [ -d "$d" ] || continue
  chown -R 1000:1000 "$d"   # always: files copied in by hand as root (a state move) must not stay root-owned
done
chmod 750 /var/lib/aia 2>/dev/null || true
chmod 700 /var/lib/aimost 2>/dev/null || true

# the chat bridge's config (ai-most) from the mounted template and the secret files, written by the agent into its own home
# (a no-op without /etc/aia-bot/connection.env); a bad template stops the container
[ "$mode" = selftest ] || "$here/run-as.sh" agent -- "$here/install-bridge.sh"

# the model provider (provider.conf + secret files -> ~/.config/providers, config.json): a missing key or setting stops the container
[ "$mode" = selftest ] || "$here/run-as.sh" agent -- "$here/install-provider.sh"
# the role's tooling: ssh config and key, plan env, git identity (each one is optional)
[ "$mode" = selftest ] || "$here/run-as.sh" agent -- "$here/install-tools.sh"

# the writable workspace from git (AIA_BOT_MP_SYNC=1, mp.conf): clone what is missing; a failure does not stop the container,
# the session starts in its home and the clone can be repeated (`mp-clone.sh sync`, `aia-bot mp <role>`)
if [ "${AIA_BOT_MP_SYNC:-}" = 1 ] && [ "$mode" != selftest ]; then
  "$here/run-as.sh" agent -- "$here/mp-clone.sh" sync || echo "entrypoint: mp-clone failed; the session starts without the workspace clone" >&2
fi

case "$mode" in
  supervise) exec "$here/supervise.sh" ;;
  selftest)  exec "$here/init-firewall.sh" --selftest ;;
  exec)      [ $# -gt 0 ] || { echo "entrypoint: exec needs a command" >&2; exit 2; }
             exec "$here/run-as.sh" --secret DEEPSEEK_API_KEY=deepseek-key agent -- "$@" ;;
  *) echo "entrypoint: unknown mode '$mode' (supervise | exec <cmd> | selftest)" >&2; exit 2 ;;
esac
