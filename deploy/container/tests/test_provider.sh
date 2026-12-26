#!/usr/bin/env bash
# The model provider layer: provider.conf + secret files -> ~/.config/providers, config.json; the firewall allows the proxy;
# the agent session starts through the provider's launcher. No real model endpoint is called: an OAuth session gets a fake
# claude binary that records its environment, a key provider talks to the stand-in model of fixtures/fake_model.py.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir)
wait_for() { local n=$1; shift; for _ in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
owner() { docker run --rm -v "$1:/h" --entrypoint "" "$IMAGE" chown -R 1000:1000 /h; }

# --- 1. OAuth subscription provider (claude): files, config.json, launcher, session environment ----------------------------
o="$d/oauth"; mkdir -p "$o/conf" "$o/secrets" "$o/home/.config/ai-most-agents" "$d/out"
printf '{"keep": true}\n' > "$o/home/.config/ai-most-agents/config.json"
cat > "$o/conf/provider.conf" <<'EOF'
PROVIDER=claude
PROXY=http://127.0.0.1:3128
TZ=Europe/Amsterdam
MODEL=opus[1m]
WINDOW=1000000
EOF
printf 'claude-token agent\n' > "$o/conf/secrets.conf"
printf 'localhost\n' > "$o/conf/allowlist.txt"
printf 'sk-ant-oat01-dummy-token' > "$o/secrets/claude-token"
cat > "$d/fake-claude" <<'FAKE'
#!/bin/sh
{ echo "args=$*"
  echo "token=$([ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ] && echo present || echo absent)"
  echo "model=${ANTHROPIC_MODEL:-unset}"
  echo "win=${CLAUDE_CODE_MAX_CONTEXT_TOKENS:-unset}"
  echo "proxy=${HTTPS_PROXY:-unset}"
  echo "allproxies=${HTTPS_PROXY:-}|${HTTP_PROXY:-}|${ALL_PROXY:-}"
  echo "tz=${TZ:-unset}"
} > /out/oauth.env
sleep 3
FAKE
chmod 755 "$d/fake-claude"
owner "$o/home"
c=$(newname oauth); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice -e AIA_CONTEXT_TIERS="40 50 60" \
  -v "$o/conf:/etc/aia-bot:ro" -v "$o/secrets:/run/secrets:ro" -v "$o/home:/home/agent" \
  -v "$d/fake-claude:/usr/local/bin/claude:ro" -v "$d/out:/out" "$IMAGE" >/dev/null
wait_for 30 test -s "$d/out/oauth.env" || fail "the oauth session did not reach the launcher: $(docker logs "$c" 2>&1 | tail -6)"
env=$(cat "$d/out/oauth.env" 2>/dev/null)
case "$env" in *token=present*) ok "provider claude: the OAuth token of the secret file reaches claude" ;; *) fail "oauth token: $env" ;; esac
case "$env" in *model=opus\[1m\]*) ok "provider claude: the model comes from provider.conf" ;; *) fail "oauth model: $env" ;; esac
case "$env" in *win=1000000*) ok "provider claude: the window comes from provider.conf" ;; *) fail "oauth window: $env" ;; esac
case "$env" in *proxy=http://127.0.0.1:3128*) ok "provider claude: the proxy comes from provider.conf" ;; *) fail "oauth proxy: $env" ;; esac
case "$env" in *allproxies=http://127.0.0.1:3128\|http://127.0.0.1:3128\|http://127.0.0.1:3128*) ok "provider claude: HTTPS_PROXY, HTTP_PROXY and ALL_PROXY are all set" ;; *) fail "oauth all proxies: $env" ;; esac
case "$env" in *tz=Europe/Amsterdam*) ok "provider claude: the time zone comes from provider.conf" ;; *) fail "oauth tz: $env" ;; esac
docker logs "$c" 2>&1 | grep -q 'agent-session: provider claude, launcher claude-claude' && ok "the session started through claude-claude" || fail "launcher line: $(docker logs "$c" 2>&1 | tail -3)"
check "the token file is in the provider folder, mode 600, and the secret's value" sh -c 'umask 077; [ "$(stat -c %a "$1/.config/providers/claude/token")" = 600 ] && [ "$(cat "$1/.config/providers/claude/token")" = sk-ant-oat01-dummy-token ]' _ "$o/home"
check "proxy and tz are files of the provider folder, mode 600" sh -c '[ "$(cat "$1/.config/providers/claude/proxy")" = http://127.0.0.1:3128 ] && [ "$(cat "$1/.config/providers/claude/tz")" = Europe/Amsterdam ] && [ "$(stat -c %a "$1/.config/providers/claude/proxy")" = 600 ]' _ "$o/home"
check "the launcher claude-claude is linked into the agent's ~/.local/bin" sh -c '[ -L "$1/.local/bin/claude-claude" ] && [ "$(readlink "$1/.local/bin/claude-claude")" = /opt/aia/bin/claude-compat ]' _ "$o/home"
check "config.json: the claude object and providers map are merged, other keys stay" sh -c 'jq -e ".keep == true and .claude.preset == \"claude\" and .claude.oauth == true and .claude.model == \"opus[1m]\" and .claude.window == 1000000 and .providers.claude == \"claude-claude\"" "$1/.config/ai-most-agents/config.json"' _ "$o/home"
check "the work dir is trusted in the provider's own .claude.json" sh -c 'jq -e ".projects[\"/home/agent/work\"].hasTrustDialogAccepted == true" "$1/.config/providers/claude/claude/.claude.json"' _ "$o/home"

# --- 1b. a named OAuth account (claude-ams2): its own folder, token file, launcher and trusted config dir ------------------
a="$d/ams2"; mkdir -p "$a/conf" "$a/secrets" "$a/home/.config/ai-most-agents" "$d/out-a"
printf 'PROVIDER=claude-ams2\nPROXY=http://127.0.0.1:3128\nMODEL=opus[1m]\n' > "$a/conf/provider.conf"
printf 'claude-ams2-token agent\n' > "$a/conf/secrets.conf"; printf 'localhost\n' > "$a/conf/allowlist.txt"
printf 'sk-ant-oat01-ams2-token' > "$a/secrets/claude-ams2-token"
sed 's#/out/oauth.env#/out/ams2.env#' "$d/fake-claude" > "$d/fake-claude-a"; chmod 755 "$d/fake-claude-a"
owner "$a/home"
c=$(newname ams2); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice \
  -v "$a/conf:/etc/aia-bot:ro" -v "$a/secrets:/run/secrets:ro" -v "$a/home:/home/agent" \
  -v "$d/fake-claude-a:/usr/local/bin/claude:ro" -v "$d/out-a:/out" "$IMAGE" >/dev/null
wait_for 30 test -s "$d/out-a/ams2.env" || fail "the claude-ams2 session did not reach the launcher: $(docker logs "$c" 2>&1 | tail -6)"
case "$(cat "$d/out-a/ams2.env" 2>/dev/null)" in *token=present*) ok "provider claude-ams2: the OAuth token reaches claude" ;; *) fail "ams2 token: $(cat "$d/out-a/ams2.env" 2>&1)" ;; esac
docker logs "$c" 2>&1 | grep -q 'agent-session: provider claude-ams2, launcher claude-claude-ams2' && ok "the session started through claude-claude-ams2" || fail "ams2 launcher: $(docker logs "$c" 2>&1 | tail -3)"
check "claude-ams2: the token of claude-ams2-token is in its own provider folder" sh -c '[ "$(cat "$1/.config/providers/claude-ams2/token")" = sk-ant-oat01-ams2-token ] && [ ! -e "$1/.config/providers/claude" ]' _ "$a/home"
check "claude-ams2: config.json has the OAuth object and claude-claude-ams2" sh -c 'jq -e ".\"claude-ams2\".oauth == true and .providers.\"claude-ams2\" == \"claude-claude-ams2\"" "$1/.config/ai-most-agents/config.json"' _ "$a/home"
check "claude-ams2: the work dir is trusted in its own config dir" sh -c 'jq -e ".projects[\"/home/agent/work\"].hasTrustDialogAccepted == true" "$1/.config/providers/claude-ams2/claude/.claude.json"' _ "$a/home"

# --- 2. a missing OAuth token stops the container ---------------------------------------------------------------------------
m="$d/missing"; mkdir -p "$m/conf" "$m/secrets" "$m/home"
printf 'PROVIDER=claude\n' > "$m/conf/provider.conf"; printf 'claude-token agent optional\n' > "$m/conf/secrets.conf"; printf 'localhost\n' > "$m/conf/allowlist.txt"
owner "$m/home"
c=$(newname missing); CONTAINERS+=("$c")
docker run --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice \
  -v "$m/conf:/etc/aia-bot:ro" -v "$m/secrets:/run/secrets:ro" -v "$m/home:/home/agent" "$IMAGE" > "$d/missing.log" 2>&1
rc=$?
[ "$rc" != 0 ] && ok "provider claude without the secret claude-token: the container exits" || fail "missing token: the container started (rc $rc)"
grep -q 'claude-token' "$d/missing.log" && ok "the error names the secret claude-token" || fail "missing token message: $(tail -3 "$d/missing.log")"

# --- 3. a key provider (go): provider folder, key, config object, --aia-show, firewall proxy rule --------------------------
k="$d/key"; mkdir -p "$k/conf" "$k/secrets" "$k/home"
cat > "$k/conf/provider.conf" <<'EOF'
PROVIDER=go
PROXY=http://172.30.0.1:3128
BASE_URL=https://gateway.test/anthropic
MODEL=m-go
SUBAGENT_MODEL=m-go-sub
WINDOW=200000
EOF
printf 'go-key agent\n' > "$k/conf/secrets.conf"
printf 'localhost\n' > "$k/conf/allowlist.txt"
printf 'k-go-secret' > "$k/secrets/go-key"
owner "$k/home"
out=$(docker run --rm --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice \
  -v "$k/conf:/etc/aia-bot:ro" -v "$k/secrets:/run/secrets:ro" -v "$k/home:/home/agent" --entrypoint "" "$IMAGE" \
  bash -c '/opt/aia-bot/install-secrets.sh && /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-provider.sh && /opt/aia-bot/init-firewall.sh apply && /opt/aia-bot/run-as.sh agent -- sh -c "claude-go --aia-show; echo; stat -c %a ~/.config/providers/go/key; cat ~/.config/providers/go/key; echo; jq -c .go ~/.config/ai-most-agents/config.json" && iptables -C AIA_ALLOW -p tcp -d 172.30.0.1 --dport 3128 -j ACCEPT && echo FIREWALL-OK' 2>&1)
case "$out" in *"provider=go"*"model=m-go"*"subagent=m-go-sub"*"base=https://gateway.test/anthropic"*"window=200000"*"proxy=http://172.30.0.1:3128"*"key=found"*"oauth=no"*) ok "claude-go --aia-show: key, base url, model, window, proxy from provider.conf" ;; *) fail "aia-show: $out" ;; esac
case "$out" in *"600"*"k-go-secret"*) ok "the key is in the provider folder, mode 600" ;; *) fail "key file: $out" ;; esac
case "$out" in *"\"base_url\":\"https://gateway.test/anthropic\""*"\"model\":\"m-go\""*"\"subagent_model\":\"m-go-sub\""*"\"window\":200000"*) ok "config.json carries the provider object (base_url, model, subagent, window)" ;; *) fail "go config object: $out" ;; esac
case "$out" in *FIREWALL-OK*) ok "the firewall allows the proxy host:port from provider.conf" ;; *) fail "firewall proxy rule: $out" ;; esac
out=$(docker run --rm --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice \
  -v "$k/conf:/etc/aia-bot:ro" -v "$k/secrets:/run/secrets:ro" -v "$k/home:/home/agent" --entrypoint "" "$IMAGE" \
  bash -c '/opt/aia-bot/install-secrets.sh && /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-provider.sh && AIA_BOT_PROXY=ftp://bad /opt/aia-bot/init-firewall.sh apply; echo rc=$?' 2>&1)
case "$out" in *"rc="[1-9]*) ok "a bad PROXY stops the firewall (fail closed)" ;; *) fail "bad proxy: $out" ;; esac

# --- 4. end to end: a role on a key provider talks to the stand-in model ---------------------------------------------------
e="$d/e2e"; mkdir -p "$e/conf" "$e/secrets" "$e/home/.claude/agents"
cat > "$e/conf/provider.conf" <<'EOF'
PROVIDER=go
BASE_URL=http://127.0.0.1:8099
MODEL=test-model
WINDOW=200000
EOF
printf 'go-key agent\n' > "$e/conf/secrets.conf"; printf 'localhost\n' > "$e/conf/allowlist.txt"; printf 'k-go' > "$e/secrets/go-key"
printf -- '---\nname: alice\ndescription: test role\n---\nYou are a test role.\n' > "$e/home/.claude/agents/alice.md"
owner "$e/home"
c=$(newname e2e); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice -e AIA_BOT_PANE_GRACE=8 \
  -e AIA_CONTEXT_TIERS="50 70 80" -v "$e/conf:/etc/aia-bot:ro" -v "$e/secrets:/run/secrets:ro" -v "$e/home:/home/agent" \
  -v "$HERE/fixtures/fake_model.py:/opt/fake_model.py:ro" "$IMAGE" >/dev/null
A() { docker exec -u agent "$c" "$@"; }
T() { A tmux -S /var/lib/aia/tmux.sock "$@"; }
docker exec -d -u agent "$c" python3 /opt/fake_model.py 8099
status() { A sh -c 'claude agents --json 2>/dev/null | jq -r ".[0].status // empty"'; }
idle() { [ "$(status)" = idle ]; }
wait_for 60 idle || fail "the key-provider session did not come up: $(docker logs "$c" 2>&1 | tail -5)"
docker logs "$c" 2>&1 | grep -q 'agent-session: provider go, launcher claude-go' && ok "the session started through claude-go" || fail "e2e launcher: $(docker logs "$c" 2>&1 | tail -3)"
T send-keys -t agents:alice 'hello' Enter
wait_for 30 sh -c "docker exec -u agent $c grep -q custom-title \$(docker exec -u agent $c sh -c 'ls /home/agent/.claude/projects/*/*.jsonl')" && ok "the session on the key provider answers the stand-in model" || fail "no transcript title"
# --- DEEPSEEK_MODEL of the environment against MODEL of provider.conf -------------------------------------------------------
warn() { drun -e AIA_BOT_ROLE=alice -e DEEPSEEK_MODEL="$1" -e AIA_BOT_MODEL="$2" --user agent -- sh -c 'HOME=/home/agent /opt/aia-bot/install-provider.sh' 2>&1; }
out=$(warn model-a model-b)
case "$out" in *"WARNING: DEEPSEEK_MODEL='model-a'"*"MODEL='model-b'"*) ok "two different models: a loud warning says the environment wins" ;; *) fail "no warning: $out" ;; esac
case "$(warn model-a model-a)" in *WARNING*) fail "a warning for equal models" ;; *) ok "equal models: no warning" ;; esac
# one clock: the zone of provider.conf reaches every service started through run-as, not only the session
z=$(tmpdir); printf 'PROVIDER=go\nTZ=Asia/Tokyo\n' > "$z/provider.conf"
out=$(docker run --rm -v "$z:/etc/aia-bot:ro" --entrypoint /opt/aia-bot/run-as.sh "$IMAGE" agent -- date +%z 2>&1)
[ "$out" = +0900 ] && ok "TZ of provider.conf is the zone of the role's processes" || fail "zone: $out"
out=$(docker run --rm -v "$z:/etc/aia-bot:ro" -e AIA_BOT_TZ=UTC --entrypoint /opt/aia-bot/run-as.sh "$IMAGE" agent -- date +%z 2>&1)
[ "$out" = +0000 ] && ok "AIA_BOT_TZ is stronger" || fail "zone with AIA_BOT_TZ: $out"

exit "$FAILED"
