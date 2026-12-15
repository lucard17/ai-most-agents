#!/usr/bin/env bash
# The workspace layer: a tree of a working repository, root-owned and read-only, that the role reads and never writes.
# The tree comes either baked into a derived image (see workspace/Dockerfile.example) or from git at container start.
#   workspace-sync.sh sync         clone or update WORKSPACE_DIR from WORKSPACE_GIT_URL (pinned branch), then make it read-only
#   workspace-sync.sh --check      fail unless WORKSPACE_DIR holds the marker file
#   workspace-sync.sh --print-host print the host:port of the git URL (the firewall adds it to its allowed set)
# Settings: environment, else /etc/aia-bot/workspace.conf (KEY=VALUE lines, '#' comments):
#   WORKSPACE_DIR          the tree (default /opt/workspace)
#   WORKSPACE_MARKER       a file that must exist in the tree root (empty: not checked)
#   WORKSPACE_GIT_URL      https://host[:port]/path.git (https only: the token goes over it)
#   WORKSPACE_GIT_BRANCH   pinned branch (default main)
#   WORKSPACE_GIT_TOKEN    name of the read-only token file in /run/aia-secrets (default git-token; list it in secrets.conf, owner root)
#   WORKSPACE_GIT_USER     user name for the token (default x-access-token)
#   WORKSPACE_GIT_CA_FILE  extra CA bundle for a private git host (optional)
# The token reaches git through GIT_ASKPASS only: not in the URL, not in argv, not in the repository's config.
set -euo pipefail
conf=${AIA_BOT_WORKSPACE_CONF:-/etc/aia-bot/workspace.conf}
sdir=${AIA_BOT_SECRETS_DST:-/run/aia-secrets}
die() { echo "workspace-sync: $*" >&2; exit 1; }

# conf file values fill the variables the environment left unset (only the known keys, never sourced)
if [ -r "$conf" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|'#'*) continue ;; esac
    key=${line%%=*}; val=${line#*=}
    case "$key" in
      WORKSPACE_DIR|WORKSPACE_MARKER|WORKSPACE_GIT_URL|WORKSPACE_GIT_BRANCH|WORKSPACE_GIT_TOKEN|WORKSPACE_GIT_USER|WORKSPACE_GIT_CA_FILE)
        [ -n "${!key:-}" ] || export "$key=$val" ;;
    esac
  done < "$conf"
fi
dir=${WORKSPACE_DIR:-/opt/workspace}
marker=${WORKSPACE_MARKER:-}
branch=${WORKSPACE_GIT_BRANCH:-main}

check() {
  [ -d "$dir" ] || die "workspace $dir does not exist"
  [ -z "$marker" ] || [ -e "$dir/$marker" ] || die "marker '$marker' is not in $dir"
  return 0
}

# host:port of the git URL
print_host() {
  local url=${WORKSPACE_GIT_URL:-} hp
  [ -n "$url" ] || die "WORKSPACE_GIT_URL is not set"
  case "$url" in https://*) ;; *) die "WORKSPACE_GIT_URL must be an https URL" ;; esac
  hp=${url#https://}; hp=${hp%%/*}; hp=${hp##*@}
  case "$hp" in *:*) ;; *) hp="$hp:443" ;; esac
  case "${hp%%:*}" in ''|*[!A-Za-z0-9._-]*) die "bad host in WORKSPACE_GIT_URL" ;; esac
  case "${hp##*:}" in ''|*[!0-9]*) die "bad port in WORKSPACE_GIT_URL" ;; esac
  echo "$hp"
}

sync() {
  [ "$(id -u)" = 0 ] || die "must run as root"
  print_host >/dev/null
  case "$branch" in ''|*[!A-Za-z0-9._/-]*|-*) die "bad branch name" ;; esac
  local tfile=${WORKSPACE_GIT_TOKEN:-git-token}
  case "$tfile" in */*|.*|'') die "bad token file name" ;; esac
  [ -s "$sdir/$tfile" ] || die "token file $sdir/$tfile is missing (list it in secrets.conf, owner root)"
  mkdir -p "$dir"
  local work; work=$(mktemp -d); chmod 700 "$work"; trap 'rm -rf "$work"' RETURN
  cat > "$work/askpass" <<EOF
#!/bin/sh
case "\$1" in Username*) echo '${WORKSPACE_GIT_USER:-x-access-token}' ;; *) cat '$sdir/$tfile' ;; esac
EOF
  chmod 700 "$work/askpass"
  local g=(git -c credential.helper= -c "safe.directory=$dir" -C "$dir")
  [ -z "${WORKSPACE_GIT_CA_FILE:-}" ] || g+=(-c "http.sslCAInfo=$WORKSPACE_GIT_CA_FILE")
  export HOME=$work GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_TERMINAL_PROMPT=0 GIT_ASKPASS="$work/askpass"
  chmod -R u+w "$dir" 2>/dev/null || true   # the previous sync made it read-only
  if [ ! -d "$dir/.git" ]; then
    [ -z "$(ls -A "$dir")" ] || die "$dir is not empty and is not a git checkout"
    "${g[@]}" init -q
    "${g[@]}" remote add origin "$WORKSPACE_GIT_URL"
  else
    "${g[@]}" remote set-url origin "$WORKSPACE_GIT_URL"
  fi
  "${g[@]}" fetch -q --depth 1 origin "+refs/heads/$branch:refs/remotes/origin/$branch" \
    || die "cannot fetch branch $branch from the workspace repository"
  "${g[@]}" checkout -q -f -B "$branch" "origin/$branch"
  "${g[@]}" clean -q -fdx
  chown -R root:root "$dir"
  chmod -R a-w "$dir"
  check
  echo "workspace-sync: $dir at $("${g[@]}" rev-parse --short HEAD) ($branch)" >&2
}

case "${1:-sync}" in
  sync) sync ;;
  --check) check ;;
  --print-host) print_host ;;
  *) die "usage: workspace-sync.sh [sync|--check|--print-host]" ;;
esac
