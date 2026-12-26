#!/usr/bin/env bash
# Defects of a pilot on a VM: conf modes after install-host, an empty git repo left by a failed first sync, the glab config
# rebuilt from the secret, role-transfer remote --ssh / --gate / peers, and the aia-put-gate forced command.
# Everything but the install-host modes runs on the host (no image); the modes run as root in a throw-away container.
. "$(dirname "$0")/lib.sh"
D="$ROOT/deploy/container"
d=$(tmpdir)
FAKE_TOKEN='glpat-FAKE-0123456789'

# --- 1. install-host: conf is readable by the agent (no secrets there), the secrets stay closed ----------------------------
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  ensure_image
  stub="$d/stub"; mkdir -p "$stub"
  printf '#!/bin/sh\nexit 0\n' > "$stub/docker"; cp "$stub/docker" "$stub/systemctl"; chmod 755 "$stub/docker" "$stub/systemctl"
  cat > "$d/modes.sh" <<'EOT'
set -e
export PATH=/stub:$PATH AIA_BOT_ETC=/t/etc AIA_BOT_VAR=/t/var AIA_BOT_UNITDIR=/t/units AIA_BOT_BINDIR=/t/bin
mkdir -p /t/units /t/bin /t/etc/alice/conf/aimost/remote /t/etc/alice/conf/ssh/config.d /t/etc/alice/secrets
chmod 700 /t/etc/alice /t/etc/alice/conf /t/etc/alice/conf/aimost /t/etc/alice/conf/ssh   # a layout made by the old version
echo 'localhost' > /t/etc/alice/conf/allowlist.txt; echo 'URL=x' > /t/etc/alice/conf/connection.env
echo '{}' > /t/etc/alice/conf/aimost/remote/bob.json; echo 'Host x' > /t/etc/alice/conf/ssh/config
echo '{}' > /t/etc/alice/conf/ssh/config.d/a.conf
chmod 600 /t/etc/alice/conf/allowlist.txt /t/etc/alice/conf/connection.env /t/etc/alice/conf/aimost/remote/bob.json /t/etc/alice/conf/ssh/config /t/etc/alice/conf/ssh/config.d/a.conf
mkdir -p /t/etc/_shared/guards; echo '#!/bin/sh' > /t/etc/_shared/guards/g.sh; chmod 700 /t/etc/_shared/guards/g.sh; echo 'A=1' > /t/etc/_shared/connection.env; chmod 600 /t/etc/_shared/connection.env
echo 'SECRET' > /t/etc/alice/secrets/deepseek-key; chmod 600 /t/etc/alice/secrets/deepseek-key
bash /src/install-host.sh alice >/dev/null 2>&1
bash /src/install-host.sh alice >/dev/null 2>&1   # a second run changes nothing
for p in /t/etc/alice/conf /t/etc/alice/conf/aimost /t/etc/alice/conf/aimost/remote /t/etc/alice/conf/ssh /t/etc/alice/conf/ssh/config.d; do
  [ "$(stat -c %a "$p")" = 755 ] || { echo "dir $p is $(stat -c %a "$p")"; exit 1; }
done
for p in allowlist.txt connection.env aimost/remote/bob.json ssh/config ssh/config.d/a.conf secrets.conf; do
  [ "$(stat -c %a "/t/etc/alice/conf/$p")" = 644 ] || { echo "file $p is $(stat -c %a "/t/etc/alice/conf/$p")"; exit 1; }
done
[ "$(stat -c %a /t/etc/alice)" = 700 ] && [ "$(stat -c %a /t/etc/alice/secrets)" = 700 ] || { echo "the role dir or secrets dir opened"; exit 1; }
[ "$(stat -c %a /t/etc/alice/secrets/deepseek-key)" = 600 ] || { echo "a secret file changed mode"; exit 1; }
[ "$(stat -c %a /t/etc/_shared/guards/g.sh)" = 755 ] || { echo "a shared guard is $(stat -c %a /t/etc/_shared/guards/g.sh), not executable"; exit 1; }
[ "$(stat -c %a /t/etc/_shared/connection.env)" = 644 ] || { echo "the shared file changed"; exit 1; }
[ -x /t/bin/aia-put-gate ] || { echo "the gate is not installed"; exit 1; }
EOT
  out=$(drun -v "$D:/src:ro" -v "$stub:/stub:ro" -v "$d/modes.sh:/modes.sh:ro" -- bash /modes.sh 2>&1); rc=$?
  [ "$rc" = 0 ] && ok "install-host: conf 755 / files 644 (also on an old 700 layout; the role dir stays 700 and is not on the mount path), secrets stay closed, the gate is installed" || fail "install-host modes: $out"
else
  echo "  skip install-host modes (docker is not available)"
fi
e=$(AIA_BOT_ETC="$d/etc" AIA_BOT_VAR="$d/var" AIA_BOT_BINDIR="$d/bin" bash "$D/install-host.sh" --dry-run al 2>&1)
case "$e" in *"chmod 755 $d/etc/al/conf"*) ok "install-host --dry-run shows the conf mode step" ;; *) fail "dry-run: $e" ;; esac
case "$e" in *"aia-put-gate $d/bin/aia-put-gate"*) ok "install-host --dry-run shows the gate install" ;; *) fail "dry-run gate: $e" ;; esac
case "$e" in *'restrict,command='*aia-put-gate*) ok "install-host prints the authorized_keys line template" ;; *) fail "no authorized_keys template" ;; esac

# --- 2. mp-clone: an empty repo (a first sync that failed at fetch) is finished, a repo with commits is left alone -----------
rem="$d/remote.git"; src="$d/src"
git init -q --bare -b trunk "$rem"
git init -q -b trunk "$src"; git -C "$src" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m first
echo hello > "$src/f.txt"; git -C "$src" add f.txt; git -C "$src" -c user.name=t -c user.email=t@example.com commit -q -m second
git -C "$src" push -q "$rem" trunk
git init -q --bare -b main "$d/nested.git"
git init -q -b main "$d/nsrc"; echo n > "$d/nsrc/n.txt"; git -C "$d/nsrc" add n.txt; git -C "$d/nsrc" -c user.name=t -c user.email=t@example.com commit -q -m n
git -C "$d/nsrc" push -q "$d/nested.git" main
# git@host:/abs/path over a fake ssh that runs the remote command locally
cat > "$d/fakessh" <<'EOT'
#!/bin/sh
shift
exec sh -c "$*"
EOT
chmod 755 "$d/fakessh"
clone() { env -u MP_GIT_BASE -u MP_REPOS HOME="$d/h" AIA_BOT_MP_CONF=/nonexistent MP_DIR="$1" MP_GIT_URL="git@localhost:$rem" GIT_SSH_COMMAND="$d/fakessh" MP_REPOS="$2" MP_GIT_BASE="git@localhost:$d" bash "$D/mp-clone.sh" sync 2>&1; }
mkdir -p "$d/h" "$d/w1"; git init -q "$d/w1/mp"   # what the failed first sync left behind
out=$(clone "$d/w1/mp" ""); rc=$?
[ "$rc" = 0 ] && [ -f "$d/w1/mp/f.txt" ] && ok "mp-clone: an empty git repo is fetched and checked out" || fail "empty repo not finished ($rc): $out"
[ "$(git -C "$d/w1/mp" symbolic-ref --short HEAD)" = trunk ] && ok "mp-clone: the default branch of origin (not a fixed main) is checked out" || fail "wrong branch: $(git -C "$d/w1/mp" symbolic-ref --short HEAD)"
echo local > "$d/w1/mp/dirty.txt"; echo more >> "$d/w1/mp/f.txt"; git -C "$d/w1/mp" checkout -q -b mywork
out=$(clone "$d/w1/mp" ""); rc=$?
case "$out" in *"left as it is"*) ok "mp-clone: a repo with commits is left as it is" ;; *) fail "second run: $out" ;; esac
[ "$(git -C "$d/w1/mp" symbolic-ref --short HEAD)" = mywork ] && [ -f "$d/w1/mp/dirty.txt" ] && grep -q more "$d/w1/mp/f.txt" && ok "mp-clone: branch, untracked file and edit of a repo with commits are untouched" || fail "a repo with commits was changed"
mkdir -p "$d/w2/mp"; git init -q "$d/w2/mp"; git init -q "$d/w2/mp/nested"
out=$(clone "$d/w2/mp" "nested"); [ -f "$d/w2/mp/f.txt" ] && ok "mp-clone: the workspace repo is finished again in a fresh dir" || fail "w2: $out"
[ -f "$d/w2/mp/nested/n.txt" ] && ok "mp-clone: an empty nested repo is finished too" || fail "nested: $out"

# --- 3. glab config from the secret ----------------------------------------------------------------------------------------
g="$d/g"; mkdir -p "$g/home" "$g/sec" "$g/conf"
printf '%s' "$FAKE_TOKEN" > "$g/sec/glab-token"
run_tools() { env -i PATH="$PATH" HOME="$g/home" AIA_BOT_SECRETS_DST="$g/sec" AIA_BOT_CONF_DIR="$g/conf" GITLAB_HOST="$1" bash "$D/install-tools.sh" 2>&1; }
out=$(run_tools "https://gitlab.example.com/"); cfg="$g/home/.config/glab-cli/config.yml"
[ -f "$cfg" ] && [ "$(stat -c %a "$cfg")" = 600 ] && ok "glab: ~/.config/glab-cli/config.yml written, mode 600" || fail "glab config missing or wrong mode: $out"
grep -q "gitlab.example.com:" "$cfg" && grep -q "token: $FAKE_TOKEN" "$cfg" && grep -q 'host: gitlab.example.com' "$cfg" && ok "glab: host (no scheme, no slash) and token from the secret" || fail "glab config content"
case "$out" in *"$FAKE_TOKEN"*) fail "the token was echoed" ;; *) ok "glab: the token is not in the output" ;; esac
out=$(run_tools ""); [ ! -e "$cfg" ] && ok "glab: without GITLAB_HOST no config (and a stale one is removed)" || fail "stale glab config stays"
rm -f "$g/sec/glab-token"; out=$(run_tools "https://gitlab.example.com"); [ ! -e "$cfg" ] && ok "glab: a removed secret leaves no config" || fail "config of a removed secret stays"

# --- 4. role-transfer remote --ssh / --gate, peers -------------------------------------------------------------------------
RT="$D/role-transfer.sh"; r="$d/r"; mkdir -p "$r"
out=$(bash "$RT" remote alice --ssh "ssh -F /x/ssh_config -l deploy 203.0.113.5" --container aia-bot-alice --out "$r/a.json" 2>&1); rc=$?
[ "$rc" = 0 ] && check "remote --ssh: the full command prefix is used as it is (BatchMode added)" sh -c 'jq -e ".cmd == [\"ssh\",\"-o\",\"BatchMode=yes\",\"-F\",\"/x/ssh_config\",\"-l\",\"deploy\",\"203.0.113.5\",\"docker\",\"exec\",\"-i\",\"aia-bot-alice\",\"/opt/aia-bot/run-as.sh\",\"agent\",\"--\",\"aimost\",\"inbox\",\"put-json\",\"alice\"]" "$1"' _ "$r/a.json" || fail "remote --ssh ($rc): $out"
out=$(bash "$RT" remote alice --ssh "ssh a" --host b --out "$r/x.json" 2>&1); [ $? != 0 ] && ok "remote: --host and --ssh together are refused" || fail "both accepted"
out=$(bash "$RT" remote bob --gate --host 172.17.0.1 --user relay --out "$r/g.json" 2>&1); rc=$?
[ "$rc" = 0 ] && check "remote --gate: ssh -l U HOST put-json <role>" sh -c 'jq -e ".cmd == [\"ssh\",\"-o\",\"BatchMode=yes\",\"-l\",\"relay\",\"172.17.0.1\",\"put-json\",\"bob\"]" "$1"' _ "$r/g.json" || fail "remote --gate ($rc): $out"
out=$(bash "$RT" peers 172.17.0.1 alice bob carol --etc-root "$r/etc" --user relay 2>&1); rc=$?
[ "$rc" = 0 ] && ok "peers: exit 0" || fail "peers ($rc): $out"
check "peers: alice has configs toward bob and carol, none toward herself" sh -c 'cd "$1/etc/alice/conf/aimost/remote" && [ "$(ls)" = "bob.json
carol.json" ] && jq -e ".cmd[-2:] == [\"put-json\",\"carol\"]" carol.json' _ "$r"
check "peers: carol -> alice is ssh -l relay HOST put-json alice, readable by the agent (644)" sh -c 'f="$1/etc/carol/conf/aimost/remote/alice.json"; jq -e ".cmd == [\"ssh\",\"-o\",\"BatchMode=yes\",\"-l\",\"relay\",\"172.17.0.1\",\"put-json\",\"alice\"]" "$f" && [ "$(stat -c %a "$f")" = 644 ]' _ "$r"
out=$(bash "$RT" peers 172.17.0.1 alice --etc-root "$r/etc2" 2>&1); [ $? != 0 ] && ok "peers: one role is refused" || fail "peers with one role accepted"

# --- 5. the gate ------------------------------------------------------------------------------------------------------------
GATE="$D/bin/aia-put-gate"; fb="$d/fb"; mkdir -p "$fb"
cat > "$fb/docker" <<'EOT'
#!/bin/sh
if [ "$1" = inspect ]; then
  case "$4" in *stopped*) echo false ;; *gone*) exit 1 ;; *) echo true ;; esac
  exit 0
fi
echo "ARGS: $*" > "$FB_LOG"; cat >> "$FB_LOG"
EOT
chmod 755 "$fb/docker"
gate() { SSH_ORIGINAL_COMMAND="$1" AIA_PUT_GATE_DOCKER="$fb/docker" FB_LOG="$fb/log" bash "$GATE" 2>&1; }
rm -f "$fb/log"; out=$(printf '{"ev":1}\n' | gate "put-json bob"); rc=$?
[ "$rc" = 0 ] && [ "$(head -1 "$fb/log")" = "ARGS: exec -i aia-bot-bob /opt/aia-bot/run-as.sh agent -- aimost inbox put-json bob" ] && ok "gate: put-json <role> runs the exact docker exec" || fail "gate accept ($rc): $out $(cat "$fb/log" 2>/dev/null)"
[ "$(sed -n 2p "$fb/log")" = '{"ev":1}' ] && ok "gate: stdin passes through to the command" || fail "gate stdin: $(cat "$fb/log")"
for bad in "" "bash" "put-json" "put-json bob; id" "put-json Bob" "put-json bob carol" 'put-json $(id)' "put-json ../x" "docker ps" "put-json  bob" "get-json bob"; do
  rm -f "$fb/log"; out=$(gate "$bad" </dev/null); rc=$?
  [ "$rc" = 2 ] && [ ! -e "$fb/log" ] && [ "$(printf '%s\n' "$out" | wc -l)" = 1 ] && ok "gate refuses '$bad' (exit 2, one line)" || fail "gate '$bad': rc=$rc $out"
done
for c in "put-json stopped-one" "put-json gone"; do out=$(gate "$c" </dev/null); rc=$?; [ "$rc" = 2 ] && ok "gate refuses a container that is not running ($c)" || fail "gate '$c' rc=$rc"; done

# --- 6. no path around the proxy: provider hosts in the allowlist, in NO_PROXY, the selftest ----------------------------------
PH="$D/provider-hosts.sh"
for h in api.anthropic.com anthropic.com statsig.anthropic.com x.claude.ai claude.ai api.opencode.ai opencode.ai api.deepseek.com api.minimax.io api.openai.com chatgpt.com API.Anthropic.COM; do
  bash -c '. "$1"; provider_host_match "$2"' _ "$PH" "$h" && ok "provider host: $h is matched" || fail "provider host $h not matched"
done
for h in github.com gitlab.example.com notanthropic.com anthropic.com.evil.example openai.com example.org; do
  bash -c '. "$1"; ! provider_host_match "$2"' _ "$PH" "$h" && ok "not a provider host: $h" || fail "$h wrongly matched"
done
printf '# extra\n*.my-gateway.example\nllm.corp.example\n' > "$d/ph-extra"
AIA_BOT_PROVIDER_HOSTS="$d/ph-extra" bash -c '. "$1"; provider_host_match a.my-gateway.example && provider_host_match llm.corp.example && ! provider_host_match corp.example' _ "$PH" && ok "provider-hosts file: extra domains (and subdomains) are matched" || fail "extra provider hosts file"
FW="$D/init-firewall.sh"
printf '# list\ngit.example.org:22\napi.anthropic.com\n' > "$d/al-bad.txt"
out=$(AIA_BOT_ALLOWLIST="$d/al-bad.txt" AIA_BOT_PROVIDER_HOSTS=/nonexistent bash "$FW" --selftest 2>&1); rc=$?
[ "$rc" != 0 ] && case "$out" in *"provider host api.anthropic.com must go through PROXY, remove it from al-bad.txt"*) ok "firewall: a provider host in the allowlist stops the start with a clear line" ;; *) fail "firewall message: $out" ;; esac || fail "firewall accepted a provider host ($rc): $out"
printf 'llm.corp.example\n' > "$d/al-extra.txt"
out=$(AIA_BOT_ALLOWLIST="$d/al-extra.txt" AIA_BOT_PROVIDER_HOSTS="$d/ph-extra" bash "$FW" --selftest 2>&1); rc=$?
[ "$rc" != 0 ] && case "$out" in *"provider host llm.corp.example must go through PROXY"*) ok "firewall: a host of conf/provider-hosts is refused too" ;; *) fail "extra file message: $out" ;; esac || fail "extra provider host accepted"
out=$(AIA_BOT_ALLOWLIST="$d/al-bad.txt" bash "$FW" apply 2>&1); [ $? != 0 ] && ok "firewall apply refuses it as well (fail closed)" || fail "apply accepted"

# NO_PROXY in the session environment (install-provider.sh, as the agent)
np() { env -i PATH="$PATH" HOME="$d/np-home" AIA_BOT_PROVIDER_CONF=/nonexistent AIA_BOT_SECRETS_DST="$d/np-sec" AIA_BOT_PROVIDER=deepseek AIA_BOT_PROXY=http://127.0.0.1:3128 "$@" bash "$D/install-provider.sh" 2>&1; }
mkdir -p "$d/np-home" "$d/np-sec"
out=$(np NO_PROXY="localhost,127.0.0.1,.anthropic.com"); [ $? != 0 ] && case "$out" in *"NO_PROXY item '.anthropic.com' lets a model provider skip the proxy"*) ok "NO_PROXY naming a provider domain is refused with a clear line" ;; *) fail "no_proxy message: $out" ;; esac || fail "NO_PROXY with a provider accepted"
out=$(np no_proxy="api.deepseek.com"); [ $? != 0 ] && ok "lower-case no_proxy is checked too" || fail "no_proxy accepted: $out"
out=$(np NO_PROXY="*"); [ $? != 0 ] && ok "NO_PROXY=* with a proxy is refused" || fail "NO_PROXY=* accepted"
out=$(np NO_PROXY="com"); [ $? != 0 ] && ok "NO_PROXY with a parent domain of a provider is refused" || fail "NO_PROXY=com accepted"
out=$(np NO_PROXY="localhost,127.0.0.1,::1,192.168.0.0/16,10.0.0.0/8,git.example.org"); [ $? = 0 ] && ok "the default NO_PROXY (local ranges, a git host) passes" || fail "default NO_PROXY refused: $out"
out=$(env -i PATH="$PATH" HOME="$d/np-home" AIA_BOT_PROVIDER_CONF=/nonexistent AIA_BOT_SECRETS_DST="$d/np-sec" AIA_BOT_PROVIDER=deepseek NO_PROXY="*" bash "$D/install-provider.sh" 2>&1); [ $? = 0 ] && ok "without PROXY NO_PROXY is irrelevant" || fail "no proxy, NO_PROXY: $out"

# the selftest in a container: the provider is unreachable directly (its name points at a listening fake in /etc/hosts), the proxy is reachable
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  net=$(newname net); NETS+=("$net"); docker network create "$net" >/dev/null
  px=$(newname px); CONTAINERS+=("$px")
  docker run -d --rm --name "$px" --network "$net" --network-alias proxy.test --entrypoint "" "$IMAGE" sh -c 'mkdir /tmp/w && cd /tmp/w && (python3 -m http.server 443 &) ; exec python3 -m http.server 3128' >/dev/null
  pip=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$px")
  mkdir -p "$d/fw/conf"; printf 'localhost\n' > "$d/fw/conf/allowlist.txt"
  C=(--network "$net" --cap-add NET_ADMIN --cap-add NET_RAW -v "$d/fw/conf:/etc/aia-bot:ro" --add-host "api.anthropic.com:$pip")
  sleep 2
  out=$(drun "${C[@]}" -e AIA_BOT_PROXY=http://proxy.test:3128 -- sh -c '/opt/aia-bot/init-firewall.sh && /opt/aia-bot/init-firewall.sh --selftest' 2>&1); rc=$?
  [ "$rc" = 0 ] && case "$out" in *"api.anthropic.com is not reachable directly"*) ok "selftest: the provider is not reachable directly and the proxy is" ;; *) fail "selftest output: $out" ;; esac || fail "selftest with a proxy ($rc): $out"
  out=$(drun "${C[@]}" -e AIA_BOT_PROXY=http://proxy.test:9 -- sh -c '/opt/aia-bot/init-firewall.sh && /opt/aia-bot/init-firewall.sh --selftest' 2>&1); rc=$?
  [ "$rc" != 0 ] && case "$out" in *"the proxy proxy.test:9 is not reachable"*) ok "selftest fails when the proxy is not reachable" ;; *) fail "proxy-down message: $out" ;; esac || fail "selftest passed with the proxy down"
  # the selftest can fail on a direct path: let the provider address through by hand (as a bypass would) and it must say so
  out=$(drun "${C[@]}" -e AIA_BOT_PROXY=http://proxy.test:3128 -- sh -c '/opt/aia-bot/init-firewall.sh && iptables -I AIA_ALLOW -p tcp -d '"$pip"' --dport 443 -j ACCEPT && ! /opt/aia-bot/init-firewall.sh --selftest' 2>&1) \
    && ok "selftest fails on a direct path to the provider (the check can fail)" || fail "bypass undetected: $out"
fi
exit "$FAILED"
