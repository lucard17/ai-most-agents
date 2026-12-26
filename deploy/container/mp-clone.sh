#!/usr/bin/env bash
# The writable workspace of the role: the mp workspace repository and its nested repositories, cloned over ssh into the
# role's home volume with the role's own key (~/.ssh/id_ed25519, installed by install-tools.sh from the secret ssh-key).
#   mp-clone.sh sync     clone what is missing; existing repositories are left alone (never cleaned, reset or pulled);
#                        a repository with no commits (a sync that failed at fetch) is finished: fetch + default branch
# Settings: the environment wins over /etc/aia-bot/mp.conf (KEY=VALUE, '#' comments):
#   MP_GIT_URL   the workspace repository (required; ssh URL)
#   MP_GIT_BASE  base for nested repositories: <MP_GIT_BASE>/<name>.git (optional)
#   MP_REPOS     nested repositories to clone inside the workspace, separated by spaces or commas: "ai-tools sl-back" or "ai-tools,sl-back" (a full URL is used as is);
#                list only repositories the role's GitLab account can read (an unreadable one stops the sync)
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

# A repository without commits (HEAD does not resolve: an earlier sync failed at fetch) is unfinished, not a checkout:
# fetch and check out the default branch. A repository with commits is never reset or cleaned.
has_commits() { "$git" -C "$1" rev-parse -q --verify HEAD >/dev/null 2>&1; }
# init (idempotent) + fetch + check out origin's default branch (origin HEAD, else main) in directory $1 from url $2
finish_init() {
  "$git" -C "$1" init -q
  "$git" -C "$1" remote add origin "$2" 2>/dev/null || "$git" -C "$1" remote set-url origin "$2"
  "$git" -C "$1" fetch -q origin || die "cannot fetch $2"
  "$git" -C "$1" remote set-head origin -a >/dev/null 2>&1 || true
  local head
  head=$("$git" -C "$1" symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null || true)
  [ -n "$head" ] || head=origin/main
  "$git" -C "$1" checkout -q -B "${head#origin/}" "$head" || die "cannot check out $head"
  echo "mp-clone: initialised $1 from $2 ($head)" >&2
}

if [ -d "$dir/.git" ] && has_commits "$dir"; then
  echo "mp-clone: $dir is already a git checkout, left as it is" >&2
elif [ -d "$dir/.git" ]; then
  echo "mp-clone: $dir is a git repository without commits (an earlier sync failed), finishing it" >&2
  finish_init "$dir" "$url"
elif [ ! -e "$dir" ] || [ -z "$(ls -A "$dir" 2>/dev/null)" ]; then
  mkdir -p "$(dirname "$dir")"
  "$git" clone -q "$url" "$dir" || die "cannot clone $url"
  echo "mp-clone: cloned $dir" >&2
else
  # a non-empty directory (for example a role home copied in before the workspace): start the history without touching untracked files
  finish_init "$dir" "$url"
fi

repos=${MP_REPOS:-}; repos=${repos//,/ }
for name in $repos; do
  case "$name" in
    ssh://*|https://*|git@*) rurl=$name; rdir=${name##*/}; rdir=${rdir%.git} ;;
    ''|*[!A-Za-z0-9._-]*) die "bad repo name '$name' (a plain name under the workspace, or a full URL)" ;;
    *) [ -n "${MP_GIT_BASE:-}" ] || die "MP_REPOS names '$name' but MP_GIT_BASE is not set"; rurl="${MP_GIT_BASE%/}/$name.git"; rdir=$name ;;
  esac
  case "$rdir" in *[!A-Za-z0-9._-]*|'') die "bad repo directory '$rdir'" ;; esac
  if [ -d "$dir/$rdir/.git" ]; then
    if has_commits "$dir/$rdir"; then
      echo "mp-clone: $dir/$rdir is already a git checkout, left as it is" >&2
    else
      finish_init "$dir/$rdir" "$rurl"
    fi
    continue
  fi
  "$git" clone -q "$rurl" "$dir/$rdir" || die "cannot clone $rurl"
  echo "mp-clone: cloned $dir/$rdir" >&2
done
echo "mp-clone: workspace $dir is ready" >&2
