#!/usr/bin/env bash
# The firewall: an allowlisted fake server is reachable, another one on the same network is not; a missing or empty
# allowlist makes the container exit. No internet needed.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
net=$(newname net); NETS+=("$net"); docker network create "$net" >/dev/null
for s in good bad; do
  c=$(newname $s); CONTAINERS+=("$c")
  docker run -d --rm --name "$c" --network "$net" --network-alias "$s.test" --entrypoint "" "$IMAGE" \
    sh -c 'mkdir /tmp/w && cd /tmp/w && echo hello-from-'"$s"' > index.html && exec python3 -m http.server 8080' >/dev/null
done
d=$(tmpdir); mkdir "$d/conf" "$d/secrets"
printf '# test\ngood.test:8080\n' > "$d/conf/allowlist.txt"
printf 'deepseek-key agent\n' > "$d/conf/secrets.conf"; printf 'k' > "$d/secrets/deepseek-key"
C=(--network "$net" --cap-add NET_ADMIN --cap-add NET_RAW -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro")
curlit() { echo "curl -s -m 4 http://$1:8080/ 2>&1"; }
sleep 2

# before the firewall both are reachable (the test proves nothing otherwise)
check "without the firewall both fakes are reachable" drun "${C[@]}" -- sh -c "$(curlit good.test) | grep -q hello-from-good && $(curlit bad.test) | grep -q hello-from-bad"
# the whole entrypoint, one-shot mode, as the agent
out=$(drun "${C[@]}" -- /opt/aia-bot/entrypoint.sh exec sh -c "curl -s -m 4 http://good.test:8080/; echo; curl -s -m 4 -o /dev/null -w 'bad=%{http_code}\n' http://bad.test:8080/; echo rc=\$?; id -u" 2>&1)
case "$out" in *hello-from-good*) ok "entrypoint: the allowlisted host is reachable as the agent" ;; *) fail "allowlisted host unreachable: $out" ;; esac
case "$out" in *hello-from-bad*|*"bad=200"*) fail "the unlisted host is reachable: $out" ;; *"bad=000"*) ok "entrypoint: the unlisted host on the same network is unreachable" ;; *) fail "unexpected: $out" ;; esac
check "selftest passes (policy DROP, allowed set, unlisted refused)" drun "${C[@]}" -- /opt/aia-bot/entrypoint.sh selftest
# the selftest itself must be able to fail: without rules it must not pass
check "selftest fails when the firewall is not applied" drun "${C[@]}" -- sh -c '! /opt/aia-bot/init-firewall.sh --selftest'
check "refresh keeps the allowed host reachable" drun "${C[@]}" -- sh -c '/opt/aia-bot/init-firewall.sh && /opt/aia-bot/init-firewall.sh --refresh && curl -s -m 4 http://good.test:8080/ | grep -q hello-from-good && ! curl -s -m 3 http://bad.test:8080/'
check "an IPv6 unlisted address is not reachable" drun "${C[@]}" -- sh -c '/opt/aia-bot/init-firewall.sh && ! curl -s -m 3 -g "http://[2001:db8::1]:8080/"'

# Docker's embedded resolver (127.0.0.11) asks its upstream servers from inside the container: they must stay reachable on port 53
printf 'nameserver 127.0.0.11\n# ExtServers: [203.0.113.53 host(127.0.0.53) 2001:db8::53]\n' > "$d/conf/resolv.fake"
out=$(drun "${C[@]}" -e AIA_BOT_RESOLV=/etc/aia-bot/resolv.fake -- sh -c '/opt/aia-bot/init-firewall.sh >/dev/null 2>&1; iptables -S OUTPUT; ip6tables -S OUTPUT' 2>&1)
case "$out" in *"-d 203.0.113.53/32 -p udp -m udp --dport 53 -j ACCEPT"*) ok "the upstream servers of the embedded resolver may be asked on port 53" ;; *) fail "upstream DNS not allowed: $out" ;; esac
case "$out" in *"2001:db8::53/128 -p udp"*) ok "an IPv6 upstream resolver is allowed in ip6tables" ;; *) fail "IPv6 upstream DNS not allowed: $out" ;; esac
case "$out" in *127.0.0.53*) fail "a host(...) entry was taken as an address: $out" ;; *) ok "host(...) entries are skipped" ;; esac

# fail closed
check "a missing allowlist: the container exits non-zero" drun --cap-add NET_ADMIN -v "$d/secrets:/run/secrets:ro" -- sh -c '! /opt/aia-bot/entrypoint.sh supervise'
: > "$d/conf/allowlist.txt"
check "an empty allowlist: the container exits non-zero" drun "${C[@]}" -- sh -c '! /opt/aia-bot/entrypoint.sh supervise'
printf '# only a comment\n' > "$d/conf/allowlist.txt"
check "a comment-only allowlist: the container exits non-zero" drun "${C[@]}" -- sh -c '! /opt/aia-bot/entrypoint.sh supervise'
printf 'nonexistent.invalid\n' > "$d/conf/allowlist.txt"
check "an allowlist where nothing resolves: exits non-zero" drun "${C[@]}" -- sh -c '! /opt/aia-bot/entrypoint.sh supervise'
# private IPv4 networks may be listed (hosts reached over a private link); a public range is refused (a path around the proxy)
printf 'good.test:8080\n192.168.150.0/24:22\n10.61.0.0/16:22\n' > "$d/conf/allowlist.txt"
check "a private network entry becomes a rule" drun "${C[@]}" -- sh -c '/opt/aia-bot/init-firewall.sh && iptables -S | grep -q -- "-d 192.168.150.0/24 .*--dport 22" && iptables -S | grep -q -- "-d 10.61.0.0/16 .*--dport 22"'
for bad in 0.0.0.0/0 8.8.8.0/24 172.32.0.0/16 192.169.0.0/16 10.0.0.0/7; do
  printf 'good.test:8080\n%s:443\n' "$bad" > "$d/conf/allowlist.txt"
  check "a public or too wide network is refused: $bad" drun "${C[@]}" -- sh -c '! /opt/aia-bot/init-firewall.sh'
done
printf '# test\ngood.test:8080\n' > "$d/conf/allowlist.txt"
exit "$FAILED"
