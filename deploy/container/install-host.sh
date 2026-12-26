#!/usr/bin/env bash
# Prepare an Ubuntu host for a role in a container: checks Docker Engine and the compose plugin, creates
# /etc/aia-bot/<role>/ (700; conf/ inside it 755, files 644: no secrets there, the agent reads them) and /var/lib/aia-bot/<role>/ (data), installs the systemd unit template aia-bot@.service
# and the compose file when missing. Never writes secrets.   Usage: sudo install-host.sh [--dry-run] <role>
set -euo pipefail
dry=0; [ "${1:-}" = --dry-run ] && { dry=1; shift; }
role=${1:?usage: install-host.sh [--dry-run] <role>}
case "$role" in *[!A-Za-z0-9_-]*|''|_*) echo "bad role name (letters, digits, '_' and '-'; not starting with '_': /etc/aia-bot/_shared is the host-wide folder)" >&2; exit 2 ;; esac
here=$(cd "$(dirname "$0")" && pwd)
etc=${AIA_BOT_ETC:-/etc/aia-bot}; var=${AIA_BOT_VAR:-/var/lib/aia-bot}; unitdir=${AIA_BOT_UNITDIR:-/etc/systemd/system}; bindir=${AIA_BOT_BINDIR:-/usr/local/bin}

run() { if [ "$dry" = 1 ]; then echo "[dry-run] $*"; else "$@"; fi; }
fail=0
command -v docker >/dev/null || { echo "missing: Docker Engine (https://docs.docker.com/engine/install/ubuntu/)" >&2; fail=1; }
if command -v docker >/dev/null; then
  docker compose version >/dev/null 2>&1 || { echo "missing: the docker compose plugin (apt install docker-compose-plugin)" >&2; fail=1; }
fi
[ "$fail" = 0 ] || [ "$dry" = 1 ] || exit 1
[ "$dry" = 1 ] || [ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 1; }

# data owned by uid 1000 (the agent in the image); the host user attaching to the tmux socket should be 1000 too
run install -d -m 700 "$etc/$role" "$etc/$role/conf" "$etc/$role/secrets"
run install -d -m 755 "$etc/_shared" "$etc/_shared/remote"   # host-wide overrides mounted into every role (connection.env); no secrets, may stay empty
run install -d -m 755 "$var/$role"
run install -d -m 750 -o 1000 -g 1000 "$var/$role/home" "$var/$role/run"
run install -d -m 750 -o 1000 -g 1000 "$var/$role/state"   # the chat bridge's state (inbox, cursors, question registry)
[ -e "$etc/$role/compose.yaml" ] || run install -m 644 "$here/compose.example.yaml" "$etc/$role/compose.yaml"
[ -e "$etc/$role/conf/allowlist.txt" ] || run install -m 644 "$here/allowlist.example.txt" "$etc/$role/conf/allowlist.txt"
[ -e "$etc/$role/conf/secrets.conf" ] || run install -m 644 "$here/secrets.example.conf" "$etc/$role/conf/secrets.conf"
[ -e "$etc/$role/conf/services.conf" ] || run install -m 644 "$here/services.example.conf" "$etc/$role/conf/services.conf"
[ -e "$etc/$role/conf/timers.conf" ] || run install -m 644 "$here/timers.example.conf" "$etc/$role/conf/timers.conf"
[ -e "$etc/$role/conf/connection.env.example" ] || run install -m 644 "$here/connection.env.example" "$etc/$role/conf/connection.env.example"
[ -e "$etc/$role/conf/provider.conf.example" ] || run install -m 644 "$here/provider.conf.example" "$etc/$role/conf/provider.conf.example"
[ -e "$etc/$role/conf/mp.conf.example" ] || run install -m 644 "$here/mp.conf.example" "$etc/$role/conf/mp.conf.example"
# conf holds no secrets by design (they live in secrets/, 700/600): the agent (uid 1000) inside the container reads it through the
# read-only mount, so conf and everything below it is world-readable. Also fixes a layout made by an older version (700 root).
run chmod 755 "$etc/$role/conf"
for sub in aimost ssh ai-playbooks mp-workspace bin; do [ ! -d "$etc/$role/conf/$sub" ] || run find "$etc/$role/conf/$sub" -type d -exec chmod 755 {} +; done
run find "$etc/$role/conf" -type f -exec chmod 644 {} +
run find "$etc/_shared" -type f -exec chmod u=rwX,go=rX {} +   # X: a shared guard script (hooks of every role) stays executable
# the role's own scripts for timers (conf/bin/, seen as /etc/aia-bot/bin/): root-owned, read-only in the container, executable
[ ! -d "$etc/$role/conf/bin" ] || run find "$etc/$role/conf/bin" -type f -exec chmod 755 {} +
run install -m 644 "$here/aia-bot@.service" "$unitdir/aia-bot@.service"
run install -m 755 "$here/bin/aia-put-gate" "$bindir/aia-put-gate"   # the forced command for roles on this host that write to each other
run systemctl daemon-reload

cat <<MSG

Next steps for role "$role":
  1. Build the image (needs the internet once):      deploy/container/bin/aia-bot build
  2. Put the role's model key in:                    sudo deploy/container/bin/aia-bot key $role
     (DeepSeek: the default, secret deepseek-key. Claude subscription: conf/provider.conf PROVIDER=claude or claude-<account> + aia-bot key $role claude-token)
  3. Edit the allowlist for the role:                $etc/$role/conf/allowlist.txt
  4. Put the role's agent definition (claude --agent $role) in $var/$role/home/.claude/agents/$role.md
     (for a moved role: deploy/container/role-transfer.sh import, see README "Moving a role in and out")
  5. Start it:                                       sudo systemctl enable --now aia-bot@$role
  5b. The chat bridge (optional): copy conf/connection.env.example to conf/connection.env and fill it in (no secrets in it), then
      sudo deploy/container/bin/aia-bot key $role bot-token ; sudo deploy/container/bin/aia-bot key $role edge-secret
  5b+. Playbooks (optional, needs the bridge): conf/aipb.conf with the line AIPB=1 and conf/ai-playbooks/config.json (README "Playbooks (aipb)")
  5b++. Host-wide connection overrides (optional): $etc/_shared/connection.env (CHANNEL_OWNERS=... and other keys but SESSIONS and secrets) beats
      every role's conf/connection.env at start; after editing it: deploy/container/bin/aia-bot shared-sync   (README "Chat bridge in the container")
  5c. Tools (each optional): conf/provider.conf (provider, proxy, model, window), conf/mp.conf + AIA_BOT_MP_SYNC=1 (writable mp clone),
      conf/ssh/ (config, known_hosts) and key ssh-key, conf/mp-workspace/hosts.conf, key glab-token (+ GITLAB_HOST), key plan-env, conf/gitconfig
  5d. Roles on this host that talk to each other (optional): in the host user's ~/.ssh/authorized_keys, one line per sender role,
        restrict,command="$bindir/aia-put-gate" ssh-ed25519 AAAA... <sender-role>
      and the configs: role-transfer.sh peers <host as seen from the containers> <role> <role> ...  (README "Roles on one host talk to each other";
      the container's allowlist.txt needs that host:22)
  6. Look at it:                                     deploy/container/bin/aia-bot status $role ; ... attach $role
MSG
