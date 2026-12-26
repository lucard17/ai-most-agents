#!/usr/bin/env bash
# Outbound firewall of the container: default DROP on OUTPUT (IPv4 and IPv6); allowed - loopback, established connections,
# the DNS resolvers of /etc/resolv.conf (port 53) and every host of the allowlist, resolved to addresses.
#   init-firewall.sh            apply (fails closed: exit != 0 when the allowlist is missing or empty or nothing resolves)
#   init-firewall.sh --refresh  re-resolve the allowlist and replace the allowed set atomically
#   init-firewall.sh --loop     --refresh every $AIA_BOT_REFRESH_SECONDS (600)
#   init-firewall.sh --selftest prove the rules: policy DROP, the allowed set present, an unlisted address unreachable
# Allowlist (/etc/aia-bot/allowlist.txt): one `host[:port]` per line (or a private IPv4 network `a.b.c.d/len:port` inside
# 10/8, 172.16/12, 192.168/16), '#' comments, port 443 by default.
# A model-provider host (provider-hosts.sh: Anthropic, OpenCode, DeepSeek, MiniMax, OpenAI ... plus the optional conf/provider-hosts)
# in the allowlist stops the start: the model is reached only through PROXY. The selftest also proves the provider is not reachable directly.
# With AIA_BOT_WORKSPACE_SYNC=1 the host of WORKSPACE_GIT_URL is added to the allowed set (see workspace-sync.sh).
set -euo pipefail
allow=${AIA_BOT_ALLOWLIST:-/etc/aia-bot/allowlist.txt}
resolv=${AIA_BOT_RESOLV:-/etc/resolv.conf}
chain=AIA_ALLOW
. "$(dirname "${BASH_SOURCE[0]}")/provider-hosts.sh"
die() { echo "init-firewall: $*" >&2; exit 1; }

# the proxy of the model provider: AIA_BOT_PROXY, else PROXY= of /etc/aia-bot/provider.conf -> `host port` (empty when none)
proxy_entry() {
  local proxy=${AIA_BOT_PROXY:-} conf=${AIA_BOT_PROVIDER_CONF:-/etc/aia-bot/provider.conf} rest host port def
  if [ -z "$proxy" ] && [ -r "$conf" ]; then
    proxy=$(awk -F= '!/^[[:space:]]*#/ && $1 == "PROXY" { sub(/^[^=]*=/, ""); print; exit }' "$conf")
  fi
  [ -n "$proxy" ] || return 0
  case "$proxy" in http://?*|https://?*) ;; *) die "bad PROXY '$proxy' (http://host[:port] or https://host[:port])" ;; esac
  case "$proxy" in https://*) def=443 ;; *) def=80 ;; esac
  rest=${proxy#*://}; rest=${rest%%/*}; host=${rest%%:*}; port=$def
  case "$rest" in *:*) port=${rest##*:} ;; esac
  case "$host" in ''|*[!A-Za-z0-9._-]*) die "bad host in PROXY '$proxy'" ;; esac
  case "$port" in ''|*[!0-9]*) die "bad port in PROXY '$proxy'" ;; esac
  echo "$host $port"
}

# `host port` lines of the allowlist
entries() {
  [ -s "$allow" ] || die "allowlist $allow is missing or empty"
  local n=0 line host port
  while read -r line; do
    line=${line%%#*}; line=${line//[[:space:]]/}
    [ -n "$line" ] || continue
    host=${line%%:*}; port=443
    case "$line" in *:*) port=${line##*:} ;; esac
    case "$port" in ''|*[!0-9]*) die "bad port in '$line'" ;; esac
    if [[ "$host" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.[0-9]{1,3}\.[0-9]{1,3}/([0-9]{1,2})$ ]]; then
      # a private IPv4 network (RFC 1918) only: a public range could open a path around the proxy
      local o1=${BASH_REMATCH[1]} o2=${BASH_REMATCH[2]} len=${BASH_REMATCH[3]}
      { [ "$o1" = 10 ] && [ "$len" -ge 8 ]; } || { [ "$o1" = 172 ] && [ "$o2" -ge 16 ] && [ "$o2" -le 31 ] && [ "$len" -ge 12 ]; } \
        || { [ "$o1" = 192 ] && [ "$o2" = 168 ] && [ "$len" -ge 16 ]; } \
        || die "network '$host' is not a private IPv4 range (10/8, 172.16/12, 192.168/16)"
      [ "$len" -le 32 ] || die "bad prefix in '$line'"
      echo "$host $port"; n=$((n + 1)); continue
    fi
    case "$host" in ''|*[!A-Za-z0-9._-]*) die "bad host in '$line'" ;; esac
    provider_host_match "$host" && die "provider host $host must go through PROXY, remove it from $(basename "$allow")"
    echo "$host $port"; n=$((n + 1))
  done < "$allow"
  # the git host of the workspace layer comes from its config (workspace.conf / WORKSPACE_GIT_URL), never from this script
  # (closed: WORKSPACE_FIREWALL_CLOSE_AFTER_SYNC=1 and the sync is done - the host is no longer allowed)
  if [ "${AIA_BOT_WORKSPACE_SYNC:-}" = 1 ] && [ ! -e "${AIA_BOT_WORKSPACE_CLOSED:-/run/aia-workspace-closed}" ]; then
    local hp; hp=$("$(dirname "$0")/workspace-sync.sh" --print-host) || die "workspace sync is on but its git host is unknown"
    provider_host_match "${hp%%:*}" && die "provider host ${hp%%:*} must go through PROXY, it cannot be the workspace git host"
    echo "${hp%%:*} ${hp##*:}"; n=$((n + 1))
  fi
  # the provider's proxy (provider.conf / AIA_BOT_PROXY): the model has to be reachable through it
  local pp; pp=$(proxy_entry) || exit 1
  if [ -n "$pp" ]; then echo "$pp"; n=$((n + 1)); fi
  [ "$n" -gt 0 ] || die "allowlist $allow has no entries"
}

# `family address port` lines: every entry resolved (IPv4 and IPv6)
resolved() {
  local host port a
  while read -r host port; do
    local got=0
    if [[ "$host" =~ ^[0-9.]+(/[0-9]+)?$ ]]; then echo "4 $host $port"; continue; fi
    for a in $(getent ahostsv4 "$host" 2>/dev/null | awk '{print $1}' | sort -u); do echo "4 $a $port"; got=1; done
    for a in $(getent ahostsv6 "$host" 2>/dev/null | awk '{print $1}' | sort -u); do echo "6 $a $port"; got=1; done
    [ "$got" = 1 ] || echo "init-firewall: warning: $host does not resolve" >&2
  done < <(entries)
}

have6() { ip6tables -L OUTPUT -n >/dev/null 2>&1; }

# IPv6 matters only when the container has a global address (no ip6tables and a global address = fail closed)
need6() {
  have6 && return 0
  awk '$4 == "00" {f=1} END {exit !f}' /proc/net/if_inet6 2>/dev/null \
    && die "the container has an IPv6 address but ip6tables does not work"
  return 1
}

# replace the content of the AIA_ALLOW chain in one transaction
load_chain() {   # family(4|6) lines...
  local fam=$1 cmd=iptables-restore
  [ "$fam" = 6 ] && cmd=ip6tables-restore
  { echo "*filter"; echo ":$chain - [0:0]"; echo "-F $chain"
    awk -v f="$fam" -v c="$chain" '$1 == f {print "-A " c " -p tcp -d " $2 " --dport " $3 " -j ACCEPT"}' "$tmp"
    echo "COMMIT"; } | "$cmd" --noflush
}

# The nameservers of resolv.conf, and the upstream servers of Docker's embedded resolver (127.0.0.11, on every user-defined
# network and compose project): dockerd sends its upstream queries from inside the container's network namespace, so
# policy DROP would cut them and every name outside the container would fail to resolve (EAI_AGAIN). The upstream
# servers are listed in the comment Docker writes: `# ExtServers: [8.8.8.8 8.8.4.4]` (`host(...)` entries are skipped).
resolvers() {
  awk '$1 == "nameserver" {print $2}
       /^# ExtServers: \[/ {gsub(/[\[\]]/, ""); for (i = 3; i <= NF; i++) if ($i !~ /\(/) print $i}' "$resolv"
}

apply() {
  entries >/dev/null   # validates the allowlist in this shell: a failure exits (fail closed)
  tmp=$(mktemp); trap 'rm -f "$tmp"' RETURN
  resolved > "$tmp"
  [ -s "$tmp" ] || die "no allowlisted host resolves: refusing to start without a way out that works"
  local fams="4"; need6 && fams="4 6"
  for f in $fams; do
    local t=iptables; [ "$f" = 6 ] && t=ip6tables
    "$t" -w -F OUTPUT
    "$t" -w -N "$chain" 2>/dev/null || "$t" -w -F "$chain"
    "$t" -w -P OUTPUT DROP
    "$t" -w -A OUTPUT -o lo -j ACCEPT
    "$t" -w -A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    local r
    for r in $(resolvers); do
      case "$r" in *:*) [ "$f" = 6 ] || continue ;; *) [ "$f" = 4 ] || continue ;; esac
      "$t" -w -A OUTPUT -p udp -d "$r" --dport 53 -j ACCEPT
      "$t" -w -A OUTPUT -p tcp -d "$r" --dport 53 -j ACCEPT
    done
    "$t" -w -A OUTPUT -j "$chain"
    load_chain "$f"
  done
  echo "init-firewall: applied, $(grep -c . "$tmp") allowed address(es)" >&2
}

refresh() {
  entries >/dev/null
  tmp=$(mktemp); trap 'rm -f "$tmp"' RETURN
  resolved > "$tmp"
  [ -s "$tmp" ] || { echo "init-firewall: refresh resolved nothing, keeping the current set" >&2; return 0; }
  load_chain 4
  have6 && load_chain 6 || true
  echo "init-firewall: refreshed, $(grep -c . "$tmp") allowed address(es)" >&2
}

# a TCP connect from the agent user (root only drops to it; the selftest runs as root in the container)
tcp_connect() {
  local run=(timeout 3 bash -c "exec 3<>/dev/tcp/$1/$2")
  if [ "$(id -u)" = 0 ] && id agent >/dev/null 2>&1; then run=("$(dirname "${BASH_SOURCE[0]}")/run-as.sh" agent -- "${run[@]}"); fi
  "${run[@]}" 2>/dev/null
}

selftest() {
  entries >/dev/null
  local ok=1 t
  for t in iptables ip6tables; do
    if [ "$t" = ip6tables ] && ! have6; then echo "selftest: ip6tables not available, IPv6 skipped" >&2; continue; fi
    "$t" -S OUTPUT | grep -q '^-P OUTPUT DROP' || { echo "selftest FAIL: $t policy is not DROP" >&2; ok=0; }
    "$t" -C OUTPUT -j "$chain" 2>/dev/null || { echo "selftest FAIL: $t has no jump to $chain" >&2; ok=0; }
  done
  # every resolved address is in the chain
  local fam a p
  while read -r fam a p; do
    t=iptables; [ "$fam" = 6 ] && t=ip6tables
    [ "$fam" = 6 ] && ! have6 && continue
    "$t" -C "$chain" -p tcp -d "$a" --dport "$p" -j ACCEPT 2>/dev/null || { echo "selftest FAIL: $a:$p not allowed" >&2; ok=0; }
  done < <(resolved)
  # addresses that are not listed (documentation ranges, never routable) must be refused at once or time out
  for a in 192.0.2.1 198.51.100.7; do
    if timeout 3 bash -c "exec 3<>/dev/tcp/$a/443" 2>/dev/null; then echo "selftest FAIL: $a is reachable" >&2; ok=0; fi
  done
  # no way around the proxy: a model provider is not reachable directly (as the agent), the proxy is
  local ph pp pport
  ph=$(getent ahostsv4 api.anthropic.com 2>/dev/null | awk 'NR == 1 {print $1}')
  if [ -z "$ph" ]; then echo "selftest: api.anthropic.com does not resolve here, the direct-connect check is skipped" >&2
  elif tcp_connect "$ph" 443; then echo "selftest FAIL: api.anthropic.com ($ph:443) is reachable directly, not through the proxy" >&2; ok=0
  else echo "selftest: api.anthropic.com is not reachable directly (good)" >&2; fi
  pp=$(proxy_entry) || exit 1
  if [ -n "$pp" ]; then
    read -r ph pport <<<"$pp"
    tcp_connect "$ph" "$pport" || { echo "selftest FAIL: the proxy $ph:$pport is not reachable" >&2; ok=0; }
  fi
  [ "$ok" = 1 ] && echo "selftest: ok" >&2
  [ "$ok" = 1 ]
}

case "${1:-apply}" in
  apply) apply ;;
  --refresh) refresh ;;
  --loop) while sleep "${AIA_BOT_REFRESH_SECONDS:-600}"; do refresh || true; done ;;
  --selftest) selftest ;;
  *) die "usage: init-firewall.sh [apply|--refresh|--loop|--selftest]" ;;
esac
