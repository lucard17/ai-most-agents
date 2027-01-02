#!/usr/bin/env bash
# The role's tooling config and keys in the agent's home, written at every container start as the agent (run-as.sh agent):
#   ~/.ssh/                      rebuilt from the mounted /etc/aia-bot/ssh/: config, known_hosts, config.d/*.conf (mode 700/600)
#   ~/.ssh/id_ed25519 (600)      the role's own ssh key (git push over ssh, ssh to the hosts): secret file ssh-key
#   ~/.config/aiplan/env (600)   PLAN_URL, PLAN_TOKEN, PLAN_AGENT for ai-tools/bin/plan: secret file plan-env
#   ~/.config/glab-cli/config.yml (600)   glab default config: secret glab-token + GITLAB_HOST (both needed)
#   ~/.config/mp-workspace/hosts.conf (600)   the workspace tools' ssh map, from /etc/aia-bot/mp-workspace/hosts.conf; when
#                                the same folder has `drop-proxyjump`, the ProxyJump lines are removed (a container reaches hosts directly)
#   ~/p/mp -> ~/work/mp          a symlink, only when ~/p/mp does not exist (scripts that expect the workspace at ~/p/mp)
#   ~/.gitconfig                 from /etc/aia-bot/gitconfig, when mounted (name and email for the role's commits); without it
#                                the role gets its own bot identity l17-<role> (mail at the GITLAB_HOST domain), only the keys
#                                the file does not have yet
# A removed secret leaves no copy behind (the file is deleted). Nothing here is required: a role without ssh or plan
# starts without those files. agent-session.sh also passes the secret
# file glab-token to the session as GITLAB_TOKEN; GITLAB_HOST comes from the container environment (compose / env file).
set -euo pipefail
sdir=${AIA_BOT_SECRETS_DST:-/run/aia-secrets}
confd=${AIA_BOT_CONF_DIR:-/etc/aia-bot}
die() { echo "install-tools: $*" >&2; exit 1; }

umask 077
# ssh: the config tree comes from conf/ssh/ only (the container is not the place to edit it by hand)
mkdir -p "$HOME/.ssh"; chmod 700 "$HOME/.ssh"
rm -f "$HOME/.ssh/config" "$HOME/.ssh/known_hosts"; rm -rf "$HOME/.ssh/config.d"
if [ -d "$confd/ssh" ]; then
  [ ! -f "$confd/ssh/config" ] || { cp "$confd/ssh/config" "$HOME/.ssh/config"; chmod 600 "$HOME/.ssh/config"; }
  [ ! -f "$confd/ssh/known_hosts" ] || { cp "$confd/ssh/known_hosts" "$HOME/.ssh/known_hosts"; chmod 644 "$HOME/.ssh/known_hosts"; }
  if [ -d "$confd/ssh/config.d" ]; then
    mkdir -p "$HOME/.ssh/config.d"
    for f in "$confd/ssh/config.d"/*.conf; do
      [ -f "$f" ] || continue
      case "$(basename "$f")" in *[!A-Za-z0-9._-]*) continue ;; esac
      cp "$f" "$HOME/.ssh/config.d/$(basename "$f")"; chmod 600 "$HOME/.ssh/config.d/$(basename "$f")"
    done
  fi
fi
rm -f "$HOME/.ssh/id_ed25519"
if [ -s "$sdir/ssh-key" ]; then
  cp "$sdir/ssh-key" "$HOME/.ssh/id_ed25519"; chmod 600 "$HOME/.ssh/id_ed25519"
  echo "install-tools: ssh key written to ~/.ssh/id_ed25519" >&2
fi

# plan (ai-tools/bin/plan -> ai-plan, /opt/ai-plan in the image): its env file
rm -f "$HOME/.config/aiplan/env"
if [ -s "$sdir/plan-env" ]; then
  mkdir -p "$HOME/.config/aiplan"; chmod 700 "$HOME/.config/aiplan"
  cp "$sdir/plan-env" "$HOME/.config/aiplan/env"; chmod 600 "$HOME/.config/aiplan/env"
  echo "install-tools: plan env written to ~/.config/aiplan/env" >&2
fi

# glab: no config means "not authenticated" and gitlab.com, and GLAB_CONFIG_DIR does not reach the session through pass-env.
# So the default config is rebuilt here from the secret glab-token and the host GITLAB_HOST (https://host, http://host or a bare host).
rm -f "$HOME/.config/glab-cli/config.yml"
if [ -s "$sdir/glab-token" ] && [ -n "${GITLAB_HOST:-}" ]; then
  gtok=$(tr -d '\r\n' < "$sdir/glab-token")
  case "$GITLAB_HOST" in http://*) gproto=http ;; *) gproto=https ;; esac
  ghost=${GITLAB_HOST#*://}; ghost=${ghost%%/*}
  case "$gtok$ghost" in *[!A-Za-z0-9._:@-]*|'') die "glab: the token or GITLAB_HOST has characters a config value cannot hold" ;; esac
  mkdir -p "$HOME/.config/glab-cli"; chmod 700 "$HOME/.config/glab-cli"
  printf 'host: %s\ngit_protocol: ssh\nhosts:\n  %s:\n    token: %s\n    api_host: %s\n    git_protocol: ssh\n    api_protocol: %s\n' \
    "$ghost" "$ghost" "$gtok" "$ghost" "$gproto" > "$HOME/.config/glab-cli/config.yml"
  chmod 600 "$HOME/.config/glab-cli/config.yml"
  echo "install-tools: glab config written to ~/.config/glab-cli/config.yml (host $ghost)" >&2
fi

# the workspace tools' ssh map (lib/host-ssh reads ~/.config/mp-workspace/hosts.conf). On a workstation it goes through a jump host;
# in the container the hosts are reached directly: `drop-proxyjump` next to the file removes the ProxyJump lines. Rebuilt at every start.
rm -f "$HOME/.config/mp-workspace/hosts.conf"
if [ -f "$confd/mp-workspace/hosts.conf" ]; then
  mkdir -p "$HOME/.config/mp-workspace"; chmod 700 "$HOME/.config/mp-workspace"
  if [ -e "$confd/mp-workspace/drop-proxyjump" ]; then
    { grep -viE '^[[:space:]]*ProxyJump([[:space:]=]|$)' "$confd/mp-workspace/hosts.conf" || true; } > "$HOME/.config/mp-workspace/hosts.conf"
    echo "install-tools: hosts.conf written to ~/.config/mp-workspace (ProxyJump lines dropped)" >&2
  else
    cp "$confd/mp-workspace/hosts.conf" "$HOME/.config/mp-workspace/hosts.conf"
    echo "install-tools: hosts.conf written to ~/.config/mp-workspace" >&2
  fi
  chmod 600 "$HOME/.config/mp-workspace/hosts.conf"
fi

# scripts that expect the workspace at ~/p/mp: a symlink to the writable clone, only when ~/p/mp is not there (a real directory,
# a link or a dangling link of the operator's stays). The target is created by mp-clone.sh (may not exist yet).
if [ ! -e "$HOME/p/mp" ] && [ ! -L "$HOME/p/mp" ]; then
  mkdir -p "$HOME/p"; ln -s "$HOME/work/mp" "$HOME/p/mp"
fi

# git identity: conf/gitconfig when the operator gives one; otherwise the role's own bot account (l17-<role>), and only the
# keys ~/.gitconfig does not have yet — a hand-made config of the role keeps its sections and its own name
if [ -f "$confd/gitconfig" ]; then
  cp "$confd/gitconfig" "$HOME/.gitconfig"; chmod 644 "$HOME/.gitconfig"
else
  role=${AIA_BOT_ROLE:-}
  case "$role" in ''|*[!A-Za-z0-9._-]*) role= ;; esac
  if [ -n "$role" ]; then
    # the mail domain comes from the git host (GITLAB_HOST=https://gitlab.example.com -> example.com; a leading `gitlab.` is
    # dropped), so the layer itself names no host; without GITLAB_HOST the mail is l17-<role>@agents.local
    dom=${GITLAB_HOST:-}; dom=${dom#*://}; dom=${dom%%/*}; dom=${dom%%:*}
    case "$dom" in gitlab.*.*) dom=${dom#gitlab.} ;; esac
    case "$dom" in *[!A-Za-z0-9.-]*|.*|'') dom=agents.local ;; esac
    git config --global --get user.name >/dev/null 2>&1 || git config --global user.name "l17-$role"
    git config --global --get user.email >/dev/null 2>&1 || git config --global user.email "l17-$role@$dom"
    [ ! -f "$HOME/.gitconfig" ] || chmod 644 "$HOME/.gitconfig"
  fi
fi
echo "install-tools: done" >&2
