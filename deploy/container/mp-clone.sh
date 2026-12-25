#!/usr/bin/env bash
# The writable workspace of the role: the mp workspace repository and its nested repositories, cloned over ssh into the
# role's home volume with the role's own key (~/.ssh/id_ed25519, installed by install-tools.sh from the secret ssh-key).
#   mp-clone.sh sync     clone what is missing; existing repositories are left alone (never cleaned, reset or pulled)
# Settings: the environment wins over /etc/aia-bot/mp.conf (KEY=VALUE, '#' comments):
#   MP_GIT_URL   the workspace repository (required; ssh URL)
#   MP_GIT_BASE  base for nested repositories: <MP_GIT_BASE>/<name>.git (optional)
#   MP_REPOS     nested repositories to clone inside the workspace, space separated: "ai-tools" (a full URL is used as is)
#   MP_DIR       where the workspace lives (default $HOME/work/mp)
# The clone is a normal writable git checkout: worktrees, branches, commits and `git push` over ssh work as on a workstation;
# git runs with GIT_TERMINAL_PROMPT=0 (no password prompt: ssh either has the key or fails). A non-empty MP_DIR without .git is
# initialised and checked out (untracked files, e.g. a role home already copied in under temp/, stay).
set -euo pipefail
conf=${AIA_BOT_MP_CONF:-/etc/aia-bot/mp.conf}
die() { echo "mp-clone: $*" >&2; exit 1; }
if [ -r "$conf" ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|'#'*) continue ;; esac
    key=${line%%=*}; val=${line#*=}
    case "$key" in MP_GIT_URL|MP_GIT_BASE|MP_REPOS|MP_DIR) [ -n "${!key:-}" ] || export "$key=$val" ;; esac
  done < "$conf"
fi
dir=${MP_DIR:-$HOME/work/mp}
url=${MP_GIT_URL:-}
case "${1:-sync}" in sync) ;; *) die "usage: mp-clone.sh sync" ;; esac
[ -n "$url" ] || die "MP_GIT_URL is not set (mp.conf or the environment)"
case "$url" in ssh://*|git@*|https://*) ;; *) die "MP_GIT_URL must be an ssh URL (or https)" ;; esac
export GIT_TERMINAL_PROMPT=0
git="${GIT:-git}"
export GIT_SSH_COMMAND=${GIT_SSH_COMMAND:-ssh -o BatchMode=yes}

if [ -d "$dir/.git" ]; then
  echo "mp-clone: $dir is already a git checkout, left as it is" >&2
elif [ ! -e "$dir" ] || [ -z "$(ls -A "$dir" 2>/dev/null)" ]; then
  mkdir -p "$(dirname "$dir")"
  "$git" clone -q "$url" "$dir" || die "cannot clone $url"
  echo "mp-clone: cloned $dir" >&2
else
  # a non-empty directory (for example a role home copied in before the workspace): start the history without touching untracked files
  "$git" -C "$dir" init -q
  "$git" -C "$dir" remote add origin "$url" 2>/dev/null || "$git" -C "$dir" remote set-url origin "$url"
  "$git" -C "$dir" fetch -q origin || die "cannot fetch $url"
  head=$("$git" -C "$dir" symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null || true)
  [ -n "$head" ] || head=origin/main
  "$git" -C "$dir" checkout -q -B "${head#origin/}" "$head" || die "cannot check out $head"
  echo "mp-clone: initialised $dir from $url ($head)" >&2
fi

for name in ${MP_REPOS:-}; do
  case "$name" in
    ssh://*|https://*|git@*) rurl=$name; rdir=${name##*/}; rdir=${rdir%.git} ;;
    ''|*[!A-Za-z0-9._-]*) die "bad repo name '$name' (a plain name under the workspace, or a full URL)" ;;
    *) [ -n "${MP_GIT_BASE:-}" ] || die "MP_REPOS names '$name' but MP_GIT_BASE is not set"; rurl="${MP_GIT_BASE%/}/$name.git"; rdir=$name ;;
  esac
  case "$rdir" in *[!A-Za-z0-9._-]*|'') die "bad repo directory '$rdir'" ;; esac
  if [ -d "$dir/$rdir/.git" ]; then
    echo "mp-clone: $dir/$rdir is already a git checkout, left as it is" >&2
    continue
  fi
  "$git" clone -q "$rurl" "$dir/$rdir" || die "cannot clone $rurl"
  echo "mp-clone: cloned $dir/$rdir" >&2
done
echo "mp-clone: workspace $dir is ready" >&2
