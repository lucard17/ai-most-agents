#!/usr/bin/env bash
# The chat bridge (ai-most) in the image, with no chat server: the binaries and their rights, the hooks in the managed settings,
# the connection written from the template and the secret files, the services link and dispatch under the agent user that start,
# report an unreachable host and open no port, and the firewall that lets the bridge reach only the allowlisted host.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image

# ---- the image -------------------------------------------------------------------------------------------------------------
check "aimost and aimost-hook are on the agent's PATH" drun --user agent -- sh -c 'aimost --help | grep -q "bridge between agent sessions" && command -v aimost-hook'
check "the pinned ai-most is in the image (ref and commit, with the forwarding command put-json)" drun -- sh -c 'grep -qE "^[0-9a-zA-Z._/-]+ [0-9a-f]{40}$" /opt/aimost/VERSION && aimost inbox put-json --help >/dev/null'
check "ai-most is root-owned and the agent cannot change it" drun --user agent -- sh -c '[ "$(stat -c %U /opt/aimost/src/aimost/link.py)" = root ] && ! touch /opt/aimost/x 2>/dev/null && ! touch /opt/aimost/src/aimost/x 2>/dev/null && ! touch /opt/aimost-plugin/x 2>/dev/null'
check "the plugin the session loads has the commands and no hooks" drun -- sh -c 'ls /opt/aimost-plugin/commands/inbox.md /opt/aimost-plugin/.claude-plugin/plugin.json >/dev/null && [ ! -e /opt/aimost-plugin/hooks ] && [ ! -e /opt/aimost-plugin/src ]'
check "node and the ai-plan engine are in the image (ai-tools/bin/plan needs both); no plan client on PATH" drun -- sh -c 'command -v node >/dev/null && AI_PLAN_HOME=/opt/ai-plan node /opt/ai-plan/src/plan.mjs --help >/dev/null && ! command -v plan'
check "the state directory of the bridge is the agent's and set for every process" drun --user agent -- sh -c '[ "$AIMOST_STATE_DIR" = /var/lib/aimost ] && touch /var/lib/aimost/x'

# ---- hooks: managed settings, root-owned, in every mode --------------------------------------------------------------------
out=$(drun -- sh -c 'jq -r ".hooks | tostring" /etc/claude-code/managed-settings.json')
case "$out" in *'${CLAUDE_PLUGIN_ROOT}'*) fail "a plugin root placeholder is left in the hooks" ;; *) ok "no plugin root placeholder is left in the hooks" ;; esac
case "$out" in *"/opt/aimost/bin/aimost-hook peer-guard"*"/opt/aimost/bin/aimost-hook confirm-guard"*|*"/opt/aimost/bin/aimost-hook confirm-guard"*"/opt/aimost/bin/aimost-hook peer-guard"*) ok "the bridge's guards and inbox hook are registered" ;; *) fail "the bridge's hooks are missing: $out" ;; esac
case "$out" in *"/opt/aia/bin/aia-hook stop"*) ok "the aia engine's hooks are registered too" ;; *) fail "the aia hooks are missing: $out" ;; esac
check "every registered hook command exists and is executable" drun -- sh -c 'jq -r ".hooks | .. | .command? // empty" /etc/claude-code/managed-settings.json | awk "{print \$1}" | sort -u | while read -r c; do [ -x "$c" ] || { echo "missing $c" >&2; exit 1; }; done'
check "crossSessionInbound is accepted (the wake of an idle session is not held)" drun -- sh -c 'jq -e ".crossSessionInbound == \"accept\"" /etc/claude-code/managed-settings.json'
d=$(tmpdir); mkdir "$d/conf"; printf 'Read\naipb\n' > "$d/conf/commands.allow"
check "allowlist mode keeps the hooks, and only managed hooks count" drun -v "$d/conf:/etc/aia-bot:ro" -e AIA_BOT_PERMISSIONS=allowlist -- sh -c '/opt/aia-bot/install-settings.sh && jq -e ".allowManagedHooksOnly == true and (.hooks.PreToolUse | length) > 3" /etc/claude-code/managed-settings.json'

# ---- the connection written at start ----------------------------------------------------------------------------------------
# mkconf <name> [template file]: a conf directory (the template, secrets.conf, allowlist, the plain config files) under $d
d=$(tmpdir); mkdir -p "$d/secrets"
sed -e 's/^SESSIONS=.*/SESSIONS=alice/' -e 's/:alice-helper/:alice/g' "$ROOT/deploy/container/connection.env.example" > "$d/template.env"
printf 'k' > "$d/secrets/deepseek-key"; printf 'bot-tok-111' > "$d/secrets/bot-token"; printf 'edge-sec-222\n' > "$d/secrets/edge-secret"
mkconf() {
  mkdir -p "$d/$1/aimost"
  printf 'deepseek-key agent\nbot-token agent optional\nedge-secret agent optional\n' > "$d/$1/secrets.conf"
  printf 'localhost\n' > "$d/$1/allowlist.txt"
  printf 'aimostx\n' > "$d/$1/aimost/props-prefix"; printf 'internal-name\n' > "$d/$1/aimost/private-patterns"; printf 'x\n' > "$d/$1/aimost/.hidden"
  [ -n "${2:-}" ] && cp "$2" "$d/$1/connection.env"
  return 0
}
envs=(-e AIA_BOT_ROLE=alice -e AIA_BOT_CONNECTION=main)
mkconf conf "$d/template.env"
V=(-v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" "${envs[@]}")
setup='/opt/aia-bot/install-secrets.sh && /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-bridge.sh'
out=$(drun "${V[@]}" -- sh -c "$setup && cd /home/agent/.config/aimost && stat -c '%U:%a %n' connections/main.env bots/main/alice default props-prefix private-patterns /run/aia-secrets/bot-token /run/aia-secrets/edge-secret; ls -A; cat default; cat bots/main/alice; echo; grep -E '^(EDGE_SECRET|URL|SESSIONS|OWNER)=' connections/main.env; su bridge -s /bin/sh -c 'cat /home/agent/.config/aimost/bots/main/alice /home/agent/.config/aimost/connections/main.env /run/aia-secrets/bot-token' 2>&1 | grep -c 'bot-tok-111\\|edge-sec-222'" 2>&1)
case "$out" in *"agent:600 connections/main.env"*) ok "connections/main.env: owned by the agent, mode 600" ;; *) fail "connection file rights: $out" ;; esac
case "$out" in *"agent:400 bots/main/alice"*) ok "the bot token file: mode 400, owned by the agent" ;; *) fail "bot token rights: $out" ;; esac
case "$out" in *"agent:400 /run/aia-secrets/bot-token"*"agent:400 /run/aia-secrets/edge-secret"*) ok "the secret files: mode 400, owned by the agent" ;; *) fail "secret file rights: $out" ;; esac
case "$out" in *"URL=https://chat.example.com"*"OWNER=alice"*"SESSIONS=alice"*"EDGE_SECRET=edge-sec-222"*) ok "the connection is the template plus EDGE_SECRET from its file (no trailing newline in the value)" ;; *) fail "connection content: $out" ;; esac
case "$out" in *"bot-tok-111"*) ok "the token file holds the bot token" ;; *) fail "token content: $out" ;; esac
case "$out" in *"agent:600 props-prefix"*"agent:600 private-patterns"*) ok "plain config files of conf/aimost are copied" ;; *) fail "plain config files: $out" ;; esac
case "$out" in *".hidden"*) fail "a hidden file was copied into the config" ;; *) ok "a hidden file in conf/aimost is skipped" ;; esac
case "$out" in *$'\n'0) ok "another user cannot read the token, the connection or the secret file" ;; *) fail "another user read a secret: $out" ;; esac
check "wake.list names the role with the claude adapter and no relaunch" drun "${V[@]}" -- sh -c "$setup && /opt/aia-bot/run-as.sh agent -- aimost wake show | grep -q 'alice.*adapter=claude.*relaunch=off'"
check "the inbox, marks and link state directories exist (the hooks look for them)" drun "${V[@]}" -- sh -c "$setup && [ -d /var/lib/aimost/inbox ] && [ -d /var/lib/aimost/marks ] && [ -d /var/lib/aimost/link ] && [ \"\$(stat -c %a /var/lib/aimost/inbox)\" = 700 ]"
check "a second start rewrites the connection (no stale file stays)" drun "${V[@]}" -- sh -c "$setup && touch /home/agent/.config/aimost/connections/old.env && $setup && [ ! -e /home/agent/.config/aimost/connections/old.env ] && [ -e /home/agent/.config/aimost/connections/main.env ]"
check "state already in the volume is kept by a start" drun "${V[@]}" -- sh -c "mkdir -p /var/lib/aimost/link /var/lib/aimost/inbox && chown -R agent /var/lib/aimost && echo '{\"since\": 123, \"seen\": []}' > /var/lib/aimost/link/main.alice.json && echo '{}' > /var/lib/aimost/inbox/alice.jsonl && $setup && grep -q 123 /var/lib/aimost/link/main.alice.json && [ -s /var/lib/aimost/inbox/alice.jsonl ]"

# a secret taken away leaves no token in the volume: bots/ and connections/ are rebuilt at every start
check "a removed bot-token leaves no token file in the config (bots/ is wiped at start)" drun "${V[@]}" -- sh -c "$setup && [ -s /home/agent/.config/aimost/bots/main/alice ] && rm -f /run/aia-secrets/bot-token && /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-bridge.sh && [ ! -e /home/agent/.config/aimost/bots/main/alice ] && ! grep -rq bot-tok-111 /home/agent/.config/aimost"
# a plain file of conf/aimost that would take the place of bots/ or connections/ is skipped with a warning
mkconf clash "$d/template.env"; printf 'x\n' > "$d/clash/aimost/bots"; printf 'x\n' > "$d/clash/aimost/connections"
out=$(drun -v "$d/clash:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" "${envs[@]}" -- sh -c "$setup && [ -d /home/agent/.config/aimost/bots ] && [ -d /home/agent/.config/aimost/connections ] && echo dirs-ok" 2>&1)
case "$out" in *"skipped 'bots'"*"skipped 'connections'"*"dirs-ok"*) ok "conf/aimost files named bots or connections are skipped with a warning" ;; *) fail "name clash: $out" ;; esac

# a bad template stops the start; no template is a role without the bridge
bad() {   # description, template text, the words the message must have
  printf '%s\n' "$2" > "$d/bad.env"; mkconf bad "$d/bad.env"
  out=$(drun -v "$d/bad:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" "${envs[@]}" -- sh -c "$setup; echo rc=\$?" 2>&1)
  case "$out" in *"$3"*"rc=2"*) ok "$1" ;; *) fail "$1: $out" ;; esac
}
bad "a secret in the template is refused"          $'URL=https://chat.example.com\nSESSIONS=alice\nEDGE_SECRET=abc' "holds a secret"
bad "a token in the template is refused"           $'URL=https://chat.example.com\nSESSIONS=alice\nTELEGRAM_TOKEN=abc' "holds a secret"
bad "a key (API_KEY) in the template is refused"    $'URL=https://chat.example.com\nSESSIONS=alice\nAPI_KEY=abc' "holds a secret"
bad "a lower-case key name is refused too"          $'URL=https://chat.example.com\nSESSIONS=alice\nmy_key=abc' "holds a secret"
bad "a template without the role in SESSIONS"      $'URL=https://chat.example.com\nSESSIONS=bob' "must name the role 'alice'"
bad "a template without a URL"                     $'SESSIONS=alice' "no URL"
mkconf none
out=$(drun -v "$d/none:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" "${envs[@]}" -- sh -c "$setup; echo rc=\$?; ls -A /home/agent/.config 2>&1" 2>&1)
case "$out" in *"not configured"*"rc=0"*) case "$out" in *aimost*) fail "config written without a template: $out" ;; *) ok "without a template nothing is written (a role without the bridge)" ;; esac ;; *) fail "no-template run: $out" ;; esac
check "the container stops at start on a bad template" drun --cap-add NET_ADMIN --cap-add NET_RAW -v "$d/bad:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" "${envs[@]}" -- sh -c '! /opt/aia-bot/entrypoint.sh supervise'

# ---- empty and missing secret files ------------------------------------------------------------------------------------------
mkdir -p "$d/secrets-e"; : > "$d/secrets-e/bot-token"; printf 'k' > "$d/secrets-e/deepseek-key"
check "an empty optional secret is skipped, the bridge services stay off" drun -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets-e:/run/secrets:ro" "${envs[@]}" -- sh -c "$setup && [ ! -e /run/aia-secrets/bot-token ] && [ ! -e /home/agent/.config/aimost/bots/main/alice ]"
: > "$d/secrets-e/deepseek-key"
check "an empty required secret is an error" drun -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets-e:/run/secrets:ro" -- sh -c '! /opt/aia-bot/install-secrets.sh'

# ---- the services link and dispatch: one user, start, report the unreachable host, no listening port -------------------------
sed 's#https://chat.example.com#http://chat.invalid#' "$d/template.env" > "$d/unreachable.env"
mkconf svc "$d/unreachable.env"
grep -v '^agent[[:space:]]' "$ROOT/deploy/container/services.default.conf" > "$d/svc/services.conf"
S=(--cap-add NET_ADMIN --cap-add NET_RAW "${envs[@]}" -v "$d/svc:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro")
c=$(newname bridge); CONTAINERS+=("$c")
docker run -d --name "$c" "${S[@]}" "$IMAGE" >/dev/null
for _ in $(seq 1 30); do docker logs "$c" 2>&1 | grep -q 'did not come up' && break; sleep 1; done
logs=$(docker logs "$c" 2>&1)
case "$logs" in *"start link as agent"*"start dispatch as agent"*|*"start dispatch as agent"*"start link as agent"*) ok "link and dispatch start, both as the agent" ;; *) fail "services did not start: $logs" ;; esac
case "$logs" in *"aimost link: [main] did not come up:"*"retry in"*) ok "link reports the unreachable host and retries (it does not die silently)" ;; *) fail "link said nothing about the host: $logs" ;; esac
case "$logs" in *"link exited"*|*"dispatch exited"*) fail "a service exited: $logs" ;; *) ok "neither service exited" ;; esac
users=$(docker exec "$c" sh -c 'for p in $(pgrep -f "aimost (link|dispatch) serve"); do ps -o user= -p $p; done | sort | uniq -c' 2>&1)
case "$users" in *"agent"*) case "$users" in *root*|*bridge*) fail "bridge processes under another user: $users" ;; *) ok "the bridge processes run only as the agent" ;; esac ;; *) fail "no bridge process: $users" ;; esac
out=$(docker exec "$c" sh -c "awk 'NR>1 && \$4==\"0A\" {print \$2}' /proc/net/tcp /proc/net/tcp6 | grep -v '^0100007F:' | grep -v '^00000000000000000000000001000000:' | wc -l" 2>&1)
[ "$out" = 0 ] && ok "no port listens beyond loopback (the bridge only calls out)" || fail "listening sockets: $out"
check "the bridge processes have no secret in their environment" docker exec "$c" sh -c '! for p in $(pgrep -f "aimost (link|dispatch) serve"); do tr "\0" "\n" < /proc/$p/environ; done | grep -q "bot-tok-111\|edge-sec-222"'
docker rm -f "$c" >/dev/null 2>&1

# without the bot token the two services stay off, with a line that says why
mkdir -p "$d/secrets-n"; printf 'k' > "$d/secrets-n/deepseek-key"
c=$(newname bridge2); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW "${envs[@]}" -v "$d/svc:/etc/aia-bot:ro" -v "$d/secrets-n:/run/secrets:ro" "$IMAGE" >/dev/null
sleep 6; logs=$(docker logs "$c" 2>&1)
case "$logs" in *"link disabled: no secret bot-token"*"dispatch disabled: no secret bot-token"*|*"dispatch disabled: no secret bot-token"*"link disabled: no secret bot-token"*) ok "without bot-token link and dispatch are disabled, with a reason" ;; *) fail "gating: $logs" ;; esac
docker rm -f "$c" >/dev/null 2>&1

# ---- the firewall and the bridge: the allowlisted host is reached, another host is not -------------------------------------
net=$(newname net); NETS+=("$net"); docker network create "$net" >/dev/null
for s in good bad; do
  n=$(newname $s); CONTAINERS+=("$n")
  docker run -d --rm --name "$n" --network "$net" --network-alias "$s.test" --entrypoint "" "$IMAGE" \
    sh -c 'mkdir /tmp/w && cd /tmp/w && exec python3 -m http.server 8080' >/dev/null
done
sleep 2
for s in good bad; do
  sed "s#https://chat.example.com#http://$s.test:8080#" "$d/template.env" > "$d/$s.env"; mkconf "fw-$s" "$d/$s.env"
  printf 'good.test:8080\n' > "$d/fw-$s/allowlist.txt"
  out=$(docker run --rm --network "$net" --cap-add NET_ADMIN --cap-add NET_RAW "${envs[@]}" -v "$d/fw-$s:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" "$IMAGE" \
        exec sh -c 'timeout 25 aimost link once 2>&1; echo rc=$?' 2>&1)
  eval "out_$s=\$out"
done
case "$out_good" in *"is not on the server"*|*"HTTP Error"*) ok "the allowlisted host is reached by the bridge (the fake server answered, the bridge read the answer)" ;; *) fail "allowlisted host not reached: $out_good" ;; esac
case "$out_bad" in *"HTTP Error"*|*"is not on the server"*) fail "the bridge reached a host that is not allowlisted: $out_bad" ;; *"rc=124"*|*"timed out"*|*"did not come up"*) ok "a host outside the allowlist is not reached by the bridge" ;; *) fail "unexpected answer for the unlisted host: $out_bad" ;; esac

# the whole entrypoint: files copied into the state volume as root by hand are the agent's after the start
mkdir -p "$d/state"; drun -v "$d/state:/var/lib/aimost" -- sh -c 'mkdir -p /var/lib/aimost/link && echo x > /var/lib/aimost/link/main.alice.json && chown root:root /var/lib/aimost/link/main.alice.json'
out=$(docker run --rm --network "$net" --cap-add NET_ADMIN --cap-add NET_RAW "${envs[@]}" -v "$d/fw-good:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -v "$d/state:/var/lib/aimost" "$IMAGE" \
      exec sh -c 'stat -c "%u %n" /var/lib/aimost/link/main.alice.json' 2>&1)
case "$out" in *"1000 /var/lib/aimost/link/main.alice.json"*) ok "a root-owned file in the state volume is chowned to the agent at start" ;; *) fail "state ownership: $out" ;; esac
# ---- the host-wide override (_shared/connection.env) and --reload ----------------------------------------------------------
mkdir -p "$d/shared"; sed '/^CHANNEL_OWNERS=/d' "$d/template.env" > "$d/ov.env"; printf 'CHANNEL_OWNERS=a:old\n' >> "$d/ov.env"; mkconf ov "$d/ov.env"
printf '# shared\nCHANNEL_OWNERS=a:one,b:two\nSESSIONS=mallory\nEDGE_SECRET=leak-999\nnot a line\n' > "$d/shared/connection.env"
O=(-v "$d/ov:/etc/aia-bot:ro" -v "$d/shared:/etc/aia-bot-shared:ro" -v "$d/secrets:/run/secrets:ro" "${envs[@]}")
out=$(drun "${O[@]}" -- sh -c "$setup; grep -E '^(CHANNEL_OWNERS|SESSIONS|EDGE_SECRET)=' /home/agent/.config/aimost/connections/main.env" 2>&1)
case "$out" in *"CHANNEL_OWNERS=a:one,b:two"*) case "$out" in *a:old*) fail "the template's value stayed: $out" ;; *) ok "the shared CHANNEL_OWNERS replaces the role's" ;; esac ;; *) fail "shared override: $out" ;; esac
case "$out" in *leak-999*|*mallory*) fail "SESSIONS or a secret came from the shared file: $out" ;; *"SESSIONS is not allowed"*) ok "SESSIONS and secrets in the shared file are skipped, the value is not printed" ;; *) fail "no warning for SESSIONS: $out" ;; esac
mkdir -p "$d/shared/remote" "$d/ov/aimost/remote"
for r in alice bob carol; do printf '{"cmd":["shared-%s"]}' "$r" > "$d/shared/remote/$r.json"; done; printf '{"cmd":["own-carol"]}' > "$d/ov/aimost/remote/carol.json"
out=$(drun "${O[@]}" -- sh -c "$setup; cd /home/agent/.config/aimost/remote && ls | tr '\n' ' ' && cat bob.json carol.json" 2>&1)
case "$out" in *"bob.json carol.json "*shared-bob*own-carol*) ok "the shared address book: every receiver but the role itself, the role's own file wins" ;; *) fail "shared remotes: $out" ;; esac
c=$(newname reload); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW "${O[@]}" "$IMAGE" >/dev/null
lp() { docker exec "$c" pgrep -f 'aimost link serve' | sort | tr '\n' ' '; }
dp() { docker exec "$c" pgrep -f 'aimost dispatch serve' | sort | tr '\n' ' '; }
sp() { docker exec "$c" pgrep -f 'agent-session.sh' | sort | tr '\n' ' '; }
for _ in $(seq 1 30); do [ -n "$(lp)" ] && [ -n "$(dp)" ] && break; sleep 1; done
sleep 2; l1=$(lp); d1=$(dp); s1=$(sp)
printf 'CHANNEL_OWNERS=a:three\n' > "$d/shared/connection.env"; printf '{"cmd":["late"]}' > "$d/shared/remote/dave.json"
out=$(docker exec "$c" /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-bridge.sh --reload 2>&1)
check "--reload rewrites the live connection" docker exec "$c" grep -qx 'CHANNEL_OWNERS=a:three' /home/agent/.config/aimost/connections/main.env
check "--reload brings a new address" docker exec "$c" test -s /home/agent/.config/aimost/remote/dave.json
for _ in $(seq 1 15); do l2=$(lp); [ -n "$l2" ] && [ "$l2" != "$l1" ] && break; sleep 1; done
[ -n "$l1" ] && [ -n "$l2" ] && [ "$l2" != "$l1" ] && ok "--reload restarts link (the supervisor starts it again)" || fail "link: before '$l1', after '$l2': $out"
[ -n "$d1" ] && [ "$(dp)" = "$d1" ] && [ -n "$s1" ] && [ "$(sp)" = "$s1" ] && ok "--reload leaves dispatch and the session alone" || fail "dispatch '$d1' -> '$(dp)', session '$s1' -> '$(sp)'"
docker rm -f "$c" >/dev/null 2>&1
exit "$FAILED"
