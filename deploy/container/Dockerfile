# One agent role in a container: Claude Code on the DeepSeek provider, an outbound firewall, secrets by owner.
# Build from the repository root:  docker build -f deploy/container/Dockerfile -t aia-bot:latest .
FROM ubuntu:24.04

ARG CLAUDE_CODE_VERSION=2.1.345
# bypass | dontAsk | allowlist - the permission mode written into the managed settings (can be overridden per container at run time)
ARG AIA_BOT_PERMISSIONS=bypass
# the ai-most chat bridge (public repository): a release tag (the default, v0.2.19: the forwarding of inbox events) or a full commit. A tag can be
# moved, a commit cannot: with a tag, give AIMOST_COMMIT too and the build stops when the tag points elsewhere.
ARG AIMOST_REPO=https://github.com/lucard17/ai-most.git
ARG AIMOST_REF=v0.2.19
ARG AIMOST_COMMIT=7f47bcb9a36d2ecdd28f5f397711a921326cd21d

SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl git jq tini tmux iptables dnsutils libc-bin python3 util-linux procps \
 && rm -rf /var/lib/apt/lists/*

# unprivileged users: agent runs the role and, with it, the chat bridge (ai-most keeps one user's inbox, marks and tokens; a second
# user would not see them); bridge is for a service that must stay apart from the agent (nothing runs as it by default)
# (ubuntu:24.04 ships a default "ubuntu" user on uid 1000: replace it)
RUN userdel -r ubuntu 2>/dev/null || true \
 && groupadd -g 1000 agent && useradd -m -u 1000 -g 1000 -s /bin/bash agent \
 && groupadd -g 1001 bridge && useradd -m -u 1001 -g 1001 -s /bin/bash bridge

# Claude Code: the official installer (needs the internet at build time only), then moved to a root-owned place
RUN set -eux; \
    export HOME=/tmp/claude-install; mkdir -p "$HOME"; \
    curl -fsSL https://claude.ai/install.sh | bash -s "${CLAUDE_CODE_VERSION}"; \
    mkdir -p /opt/claude; \
    cp -L "$HOME/.local/bin/claude" /opt/claude/claude; \
    chown -R root:root /opt/claude; chmod 755 /opt/claude /opt/claude/claude; \
    ln -s /opt/claude/claude /usr/local/bin/claude; \
    rm -rf "$HOME"; \
    /opt/claude/claude --version

# the ai-most bridge: a pinned checkout, root-owned and not writable by the agent, `aimost` and `aimost-hook` on PATH.
# /opt/aimost is the code (hooks are registered from its hooks.json by install-settings.sh); /opt/aimost-plugin is the same
# plugin without hooks and code: only the commands (/ai-most:inbox, /inbox, /session-mode) and the remind skill, loaded with --plugin-dir
# (a wake of a live session says "/inbox", so the session must have it; the hooks come from the managed settings, once).
RUN set -eux; \
    d=$(mktemp -d); \
    git init -q "$d/src"; git -C "$d/src" remote add origin "${AIMOST_REPO}"; \
    git -C "$d/src" fetch -q --depth 1 origin "${AIMOST_REF}"; git -C "$d/src" checkout -q FETCH_HEAD; \
    want="${AIMOST_COMMIT:-${AIMOST_REF}}"; \
    sha=$(git -C "$d/src" rev-parse HEAD); \
    echo "$want" | grep -qE "^[0-9a-f]{40}$" || { echo "AIMOST_REF must be a full commit, or AIMOST_COMMIT must be" >&2; exit 1; }; \
    [ "$sha" = "$want" ] || { echo "ai-most ${AIMOST_REF} is $sha, not $want" >&2; exit 1; }; \
    mkdir -p /opt/aimost /opt/aimost-plugin; \
    cp -r "$d/src/bin" "$d/src/src" "$d/src/hooks" "$d/src/.claude-plugin" "$d/src/LICENSE" /opt/aimost/; \
    cp -r "$d/src/commands" "$d/src/skills" "$d/src/.claude-plugin" /opt/aimost-plugin/; \
    rm -rf "$d" /opt/aimost/bin/__pycache__; \
    python3 -m compileall -q /opt/aimost/src; \
    chown -R root:root /opt/aimost /opt/aimost-plugin; chmod -R go-w /opt/aimost /opt/aimost-plugin; \
    printf '#!/bin/sh\nexec /opt/aimost/bin/aimost "$@"\n' > /usr/local/bin/aimost; \
    printf '#!/bin/sh\nexec /opt/aimost/bin/aimost-hook "$@"\n' > /usr/local/bin/aimost-hook; \
    chmod 755 /usr/local/bin/aimost /usr/local/bin/aimost-hook; \
    echo "${AIMOST_REF} $sha" > /opt/aimost/VERSION; \
    /usr/local/bin/aimost --help >/dev/null

# the aia skills (/self-compact, /wake-up, /pre-compact, /home, /self-restart, /session-config): /opt/aia-plugin is this repository's plugin
# without hooks and code, loaded with --plugin-dir like /opt/aimost-plugin (the hooks come from the managed settings, once; `aia` is on PATH)
COPY skills /opt/aia-plugin/skills
COPY .claude-plugin/plugin.json /opt/aia-plugin/.claude-plugin/plugin.json

# the aia engine (stdlib Python) and the launcher; claude-capped is a stand-in: the container's memory limit does its job
COPY src/aia /opt/aia/src/aia
COPY bin/aia bin/aia-hook bin/claude-compat bin/claude-deepseek /opt/aia/bin/
COPY hooks/hooks.json /opt/aia/hooks/hooks.json
COPY deploy/container/bin/claude-capped /opt/aia/bin/claude-capped
COPY deploy/container/entrypoint.sh deploy/container/init-firewall.sh deploy/container/supervise.sh \
     deploy/container/run-as.sh deploy/container/install-secrets.sh deploy/container/install-settings.sh \
     deploy/container/install-bridge.sh \
     deploy/container/agent-session.sh deploy/container/workspace-sync.sh deploy/container/statusline.sh /opt/aia-bot/
COPY deploy/container/managed-settings.json /opt/aia-bot/managed-settings.json
COPY deploy/container/services.default.conf /opt/aia-bot/services.default.conf
RUN chown -R root:root /opt/aia /opt/aia-bot /opt/aia-plugin \
 && chmod -R go-w /opt/aia /opt/aia-bot /opt/aia-plugin \
 && chmod 755 /opt/aia/bin/* /opt/aia-bot/*.sh \
 && for b in aia aia-hook claude-compat claude-deepseek claude-capped; do ln -s "/opt/aia/bin/$b" "/usr/local/bin/$b"; done \
 && echo "${AIA_BOT_PERMISSIONS}" > /opt/aia-bot/default-permissions \
 && git config --system --add safe.directory /opt/workspace \
 && mkdir -p /etc/claude-code /etc/aia-bot /var/lib/aia /var/lib/aimost \
 && chown agent:agent /var/lib/aia /var/lib/aimost \
 && AIA_BOT_PERMISSIONS=bypass /opt/aia-bot/install-settings.sh   # placeholder file; allowlist needs the command list, so the entrypoint writes the real one at start

# the ai-most state (inbox, cursors, question registry) is a volume of its own, for every process in the container (also docker exec)
ENV AIA_BOT_ROLE=agent AIMOST_STATE_DIR=/var/lib/aimost
WORKDIR /home/agent
ENTRYPOINT ["/usr/bin/tini", "--", "/opt/aia-bot/entrypoint.sh"]
CMD ["supervise"]
