#!/usr/bin/env bash
# Write the ai-most (chat bridge) config of this role, as the agent user, at every container start:
#   <config>/connections/<name>.env   the mounted template /etc/aia-bot/connection.env (no secrets) + EDGE_SECRET from the secret file
#   <config>/bots/<name>/<role>       the bot token, from the secret file bot-token
#   <config>/default                  the connection name
#   <config>/wake.list                the role, adapter claude, relaunch off (the supervisor keeps the session; set AIA_BOT_WAKE_RELAUNCH)
#   <config>/<file>                   every plain file of /etc/aia-bot/aimost/ (props-prefix, private-patterns, confirm-patterns, ...)
#   playbooks (aipb), only when /etc/aia-bot/aipb.conf has the line AIPB=1: PLUGINS of the connection gets ",playbooks",
#                                     <config>/plugins/playbooks.py -> /opt/aipb/contrib/aimost/playbooks.py, <config>/api-plugins gets
#                                     "ai-playbooks", /etc/aia-bot/ai-playbooks/config.json -> ~/.config/ai-playbooks/config.json (600)
# Names: AIA_BOT_ROLE (the role), AIA_BOT_CONNECTION (default "main": it names the cursor file link/<name>.<role>.json).
# The state (inbox, cursors, question registry) is in AIMOST_STATE_DIR (a volume) and is never touched here, only its directories made.
# Without the template nothing is done (a role without the bridge). Secrets only come from files in /run/aia-secrets, mode 400.
set -euo pipefail
tpl=${AIA_BOT_CONNECTION_TEMPLATE:-/etc/aia-bot/connection.env}
extra=${AIA_BOT_AIMOST_CONFIG_SRC:-/etc/aia-bot/aimost}
sdir=${AIA_BOT_SECRETS_DST:-/run/aia-secrets}
role=${AIA_BOT_ROLE:?AIA_BOT_ROLE is not set}
conn=${AIA_BOT_CONNECTION:-main}
cfg=${AIMOST_CONFIG_DIR:-$HOME/.config/aimost}
aipb_conf=${AIA_BOT_AIPB_CONF:-/etc/aia-bot/aipb.conf}
aipb_cfg_src=${AIA_BOT_AIPB_CONFIG_SRC:-/etc/aia-bot/ai-playbooks/config.json}
aipb_home=${AIPB_CONFIG_HOME:-$HOME/.config/ai-playbooks}
aipb_on=0; grep -qE '^[[:space:]]*AIPB=1[[:space:]]*$' "$aipb_conf" 2>/dev/null && aipb_on=1
die() { echo "install-bridge: $*" >&2; exit 2; }
[ -f "$tpl" ] || { echo "install-bridge: no $tpl, the chat bridge is not configured for this role" >&2; exit 0; }
case "$role$conn" in *[!A-Za-z0-9_-]*) die "the role and the connection name are letters, digits, '_' and '-' only" ;; esac
[ -n "$role" ] && [ -n "$conn" ] || die "empty role or connection name"
umask 077

# the template: KEY=VALUE lines and comments; secrets belong in files, not here (a name with SECRET, TOKEN, PASSWORD or ending in _KEY, any case;
# EDGE_KEY_ID is an id, not a key, and passes)
bad=$(grep -niE '^[[:space:]]*([A-Za-z0-9_]*(SECRET|TOKEN|PASSWORD)[A-Za-z0-9_]*|([A-Za-z0-9_]*_)?KEY)[[:space:]]*=' "$tpl" | cut -d: -f1 | paste -sd, - || true)
[ -z "$bad" ] || die "$tpl line $bad holds a secret: put it in a secret file (edge-secret for EDGE_SECRET), the template carries none"
grep -qE '^[[:space:]]*URL=[^[:space:]]' "$tpl" || die "$tpl has no URL="
sessions=$(sed -n -E 's/^[[:space:]]*SESSIONS=(.*)$/\1/p' "$tpl" | tail -1 | tr -d ' ')
case ",$sessions," in *",$role,"*) ;; *) die "SESSIONS in $tpl must name the role '$role' (it is '$sessions')" ;; esac

secret() { [ -s "$sdir/$1" ] && tr -d '\r\n' < "$sdir/$1"; }   # a secret's value; fails when the file is missing or empty

mkdir -p "$cfg" && chmod 700 "$cfg"
# connections/ and bots/ are rebuilt from the template and the secret files at every start: a removed secret leaves nothing behind
rm -rf "$cfg/connections" "$cfg/bots"; mkdir -p "$cfg/connections" "$cfg/bots/$conn"; chmod 700 "$cfg/connections" "$cfg/bots" "$cfg/bots/$conn"
out="$cfg/connections/$conn.env"
{ tr -d '\r' < "$tpl"; echo
  if [ "$aipb_on" = 1 ]; then   # the last PLUGINS= line wins in ai-most: repeat it with the playbooks plugin added
    cur=$(sed -n -E 's/^[[:space:]]*PLUGINS=(.*)$/\1/p' "$tpl" | tail -1 | tr -d ' \r')
    case ",$cur," in *,playbooks,*) ;; *) printf 'PLUGINS=%s\n' "${cur:+$cur,}playbooks" ;; esac
  fi
  if v=$(secret edge-secret); then printf 'EDGE_SECRET=%s\n' "$v"; else echo "install-bridge: no edge-secret: buttons and command posts of the chat will not verify" >&2; fi
} > "$out"
chmod 600 "$out"
printf '%s\n' "$conn" > "$cfg/default"

if [ -s "$sdir/bot-token" ]; then
  rm -f "$cfg/bots/$conn/$role"; cp "$sdir/bot-token" "$cfg/bots/$conn/$role"; chmod 400 "$cfg/bots/$conn/$role"
else
  echo "install-bridge: no bot-token: link and dispatch stay off" >&2
fi

# plain files of the bridge's config (no secrets): the props prefix, the guards' patterns, ...
if [ -d "$extra" ]; then
  for f in "$extra"/*; do
    [ -f "$f" ] || continue
    n=$(basename "$f")
    case "$n" in *[!a-z0-9._-]*|.*|default|wake.list|bots|connections) echo "install-bridge: skipped '$n' (not a name for a config file)" >&2; continue ;; esac
    rm -f "$cfg/$n"; install -m 600 "$f" "$cfg/$n"
  done
fi
# remote inboxes (docs/forwarding.md of ai-most): an event for a role that stays on another machine is forwarded by its
# command: conf/aimost/remote/<role>.json -> ~/.config/aimost/remote/<role>.json (rebuilt at every start)
rm -rf "$cfg/remote"; mkdir -p "$cfg/remote"; chmod 700 "$cfg/remote"
if [ -d "$extra/remote" ]; then
  for f in "$extra/remote"/*.json; do
    [ -f "$f" ] || continue
    n=$(basename "$f")
    case "$n" in *[!a-z0-9._-]*|.*) echo "install-bridge: skipped remote config '$n'" >&2; continue ;; esac
    cp "$f" "$cfg/remote/$n"; chmod 600 "$cfg/remote/$n"
  done
fi

# playbooks (aipb): the ai-most plugin file (the mandate grant), the plugin id the bridge may call, the CLI's own config.
# A role without AIPB=1 gets none of it; what an earlier start of this role laid down is taken away.
if [ "$aipb_on" = 1 ]; then
  mkdir -p "$cfg/plugins"
  ln -sfn /opt/aipb/contrib/aimost/playbooks.py "$cfg/plugins/playbooks.py"
  grep -qxF ai-playbooks "$cfg/api-plugins" 2>/dev/null || printf 'ai-playbooks\n' >> "$cfg/api-plugins"
  chmod 600 "$cfg/api-plugins"
  mkdir -p "$aipb_home"; chmod 700 "$aipb_home"
  if [ -f "$aipb_cfg_src" ]; then rm -f "$aipb_home/config.json"; install -m 600 "$aipb_cfg_src" "$aipb_home/config.json"
  else echo "install-bridge: AIPB=1 but no $aipb_cfg_src: aipb has no owner/channel config" >&2; fi
else
  [ "$(readlink "$cfg/plugins/playbooks.py" 2>/dev/null)" != /opt/aipb/contrib/aimost/playbooks.py ] || rm -f "$cfg/plugins/playbooks.py"
  [ "$(cat "$cfg/api-plugins" 2>/dev/null)" != ai-playbooks ] || rm -f "$cfg/api-plugins"
fi

# the wake registry: this role, the claude adapter; a closed session is not resumed by the bridge (the supervisor restarts it)
rm -f "$cfg/wake.list"
aimost wake add "$role" --adapter claude --relaunch "${AIA_BOT_WAKE_RELAUNCH:-off}" >/dev/null

# the directories the hooks look for (a hook stays silent where the state directory has no inbox or marks)
st=${AIMOST_STATE_DIR:-$HOME/.local/state/aimost}
mkdir -p "$st/inbox" "$st/marks" "$st/link"; chmod 700 "$st" "$st/inbox" "$st/marks" "$st/link" 2>/dev/null || true

echo "install-bridge: connection $conn for $role written to $cfg" >&2
