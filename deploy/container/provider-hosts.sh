#!/usr/bin/env bash
# Sourced, never run: which hosts are model providers. A role reaches its model only through the provider's proxy (PROXY in
# provider.conf); no way around it may exist: init-firewall.sh refuses such a host in allowlist.txt, install-provider.sh
# refuses such a host (or `*`) in NO_PROXY.
#   provider_domains            the domains, one per line: the built-in list plus the optional file
#                               ${AIA_BOT_PROVIDER_HOSTS:-/etc/aia-bot/provider-hosts} (one host or domain per line, '#' comments,
#                               a leading '*.' is dropped); a domain stands for itself and every subdomain
#   provider_host_match HOST    0 when HOST is a provider host (equal to a domain or below it)
#   provider_noproxy_match ITEM 0 when a NO_PROXY item would let a provider host skip the proxy (the item names it, is below it,
#                               is a parent domain of it, or is `*`)
provider_domains() {
  printf '%s\n' anthropic.com claude.com claude.ai opencode.ai deepseek.com minimax.io api.openai.com chatgpt.com
  local f=${AIA_BOT_PROVIDER_HOSTS:-/etc/aia-bot/provider-hosts} line
  [ -r "$f" ] || return 0
  while read -r line || [ -n "$line" ]; do
    line=${line%%#*}; line=${line//[[:space:]]/}; line=${line#\*.}; line=${line#.}
    [ -n "$line" ] && printf '%s\n' "${line,,}"
  done < "$f"
  return 0
}
provider_host_match() {
  local h=${1,,} d
  while read -r d; do
    [ "$h" = "$d" ] && return 0
    case "$h" in *."$d") return 0 ;; esac
  done < <(provider_domains)
  return 1
}
provider_noproxy_match() {
  local i=${1,,} d
  i=${i//[[:space:]]/}; i=${i#\*.}; i=${i#.}; i=${i%%:*}
  [ "$i" = '*' ] && return 0
  [ -n "$i" ] || return 1
  while read -r d; do
    [ "$i" = "$d" ] && return 0
    case "$i" in *."$d") return 0 ;; esac
    case "$d" in *."$i") return 0 ;; esac
  done < <(provider_domains)
  return 1
}
