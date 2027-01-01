# One agent role in a container: Claude Code on the DeepSeek provider, an outbound firewall, secrets by owner.
# Build from the repository root:  docker build -f deploy/container/Dockerfile -t aia-bot:latest .
FROM ubuntu:24.04

ARG CLAUDE_CODE_VERSION=2.1.358
# bypass | dontAsk | allowlist - the permission mode written into the managed settings (can be overridden per container at run time)
ARG AIA_BOT_PERMISSIONS=bypass
# the ai-most chat bridge (public repository): a full commit of main (or a release tag with AIMOST_COMMIT naming its commit);
# a tag can be moved, a commit cannot: the build stops when the ref points elsewhere
ARG AIMOST_REPO=https://github.com/lucard17/ai-most.git
ARG AIMOST_REF=692f7d6901ec14eaf8871fcd741378b095bfa586
ARG AIMOST_COMMIT=692f7d6901ec14eaf8871fcd741378b095bfa586
# the role's tools: node (for ai-plan, the engine behind ai-tools/bin/plan), glab (same version as on the workstation), ai-plan itself
ARG NODE_VERSION=24.15.0
ARG GLAB_VERSION=1.53.0
ARG AI_PLAN_REPO=https://github.com/lucard17/ai-plan.git
ARG AI_PLAN_REF=9f9c9ee5f927d50d98a35a747076ed9928b9a639
ARG AI_PLAN_COMMIT=9f9c9ee5f927d50d98a35a747076ed9928b9a639
# ai-playbooks (`aipb`, the CLI of the playbook plugin on the chat server). The sha MUST match the plugin package installed on the
# chat server: the CLI and the server's routes are one version. Bump both together.
ARG AIPB_REPO=https://github.com/lucard17/ai-playbooks.git
ARG AIPB_REF=593f647123cfe4c32e7315d14bfb4ba1b0899cb8
ARG AIPB_COMMIT=593f647123cfe4c32e7315d14bfb4ba1b0899cb8

SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl git jq tini tmux iptables dnsutils libc-bin python3 util-linux bsdextrautils procps openssh-client xz-utils postgresql-client \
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

# ai-playbooks: a pinned checkout, root-owned and read-only, `aipb` on PATH. /opt/aipb is the CLI and the ai-most plugin file
# (contrib/aimost/playbooks.py, linked into the bridge's config by install-bridge.sh for a role that opts in); /opt/aipb-plugin is the
# skill only (/playbook), loaded with --plugin-dir like /opt/aimost-plugin: no hooks (the hook is for the person's own terminal)
RUN set -eux; \
    d=$(mktemp -d); \
    git init -q "$d/src"; git -C "$d/src" remote add origin "${AIPB_REPO}"; \
    git -C "$d/src" fetch -q --depth 1 origin "${AIPB_REF}"; git -C "$d/src" checkout -q FETCH_HEAD; \
    want="${AIPB_COMMIT:-${AIPB_REF}}"; \
    sha=$(git -C "$d/src" rev-parse HEAD); \
    echo "$want" | grep -qE "^[0-9a-f]{40}$" || { echo "AIPB_REF must be a full commit, or AIPB_COMMIT must be" >&2; exit 1; }; \
    [ "$sha" = "$want" ] || { echo "ai-playbooks ${AIPB_REF} is $sha, not $want" >&2; exit 1; }; \
    mkdir -p /opt/aipb /opt/aipb-plugin; \
    cp -r "$d/src/bin" "$d/src/src" "$d/src/contrib" "$d/src/.claude-plugin" "$d/src/LICENSE" /opt/aipb/; \
    cp -r "$d/src/skills" "$d/src/.claude-plugin" /opt/aipb-plugin/; \
    rm -rf "$d" /opt/aipb/bin/__pycache__; \
    python3 -m compileall -q /opt/aipb/src; \
    chown -R root:root /opt/aipb /opt/aipb-plugin; chmod -R go-w /opt/aipb /opt/aipb-plugin; \
    printf '#!/bin/sh\nexec /opt/aipb/bin/aipb "$@"\n' > /usr/local/bin/aipb; chmod 755 /usr/local/bin/aipb; \
    echo "${AIPB_REF} $sha" > /opt/aipb/VERSION; \
    /usr/local/bin/aipb --help >/dev/null

# node (ai-plan runs on it), glab (the workstation's version, pinned) and ai-plan (the engine behind ai-tools/bin/plan:
# the wrapper picks it up from AI_PLAN_HOME; PLAN_URL/PLAN_TOKEN come from the secret file plan-env -> ~/.config/aiplan/env)
RUN set -eux; \
    arch=$(dpkg --print-architecture); case "$arch" in amd64) narch=x64 ;; arm64) narch=arm64 ;; *) echo "unsupported arch $arch" >&2; exit 1 ;; esac; \
    d=$(mktemp -d); \
    curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${narch}.tar.xz" | tar -xJ -C "$d"; \
    install -m 755 "$d/node-v${NODE_VERSION}-linux-${narch}/bin/node" /usr/local/bin/node; \
    rm -rf "$d"; node --version
RUN set -eux; \
    arch=$(dpkg --print-architecture); case "$arch" in amd64|arm64) ;; *) echo "unsupported arch $arch" >&2; exit 1 ;; esac; \
    d=$(mktemp -d); \
    curl -fsSL "https://gitlab.com/gitlab-org/cli/-/releases/v${GLAB_VERSION}/downloads/glab_${GLAB_VERSION}_linux_${arch}.tar.gz" | tar -xz -C "$d"; \
    install -m 755 "$d/bin/glab" /usr/local/bin/glab; \
    rm -rf "$d"; glab --version
RUN set -eux; \
    d=$(mktemp -d); \
    git init -q "$d/src"; git -C "$d/src" remote add origin "${AI_PLAN_REPO}"; \
    git -C "$d/src" fetch -q --depth 1 origin "${AI_PLAN_REF}"; git -C "$d/src" checkout -q FETCH_HEAD; \
    want="${AI_PLAN_COMMIT:-${AI_PLAN_REF}}"; \
    sha=$(git -C "$d/src" rev-parse HEAD); \
    echo "$want" | grep -qE "^[0-9a-f]{40}$" || { echo "AI_PLAN_REF must be a full commit, or AI_PLAN_COMMIT must be" >&2; exit 1; }; \
    [ "$sha" = "$want" ] || { echo "ai-plan ${AI_PLAN_REF} is $sha, not $want" >&2; exit 1; }; \
    mkdir -p /opt/ai-plan; \
    cp -r "$d/src/src" "$d/src/bin" "$d/src/package.json" /opt/ai-plan/; \
    [ ! -f "$d/src/LICENSE" ] || cp "$d/src/LICENSE" /opt/ai-plan/; \
    rm -rf "$d"; \
    chown -R root:root /opt/ai-plan; chmod -R go-w /opt/ai-plan; \
    echo "${AI_PLAN_REF} $sha" > /opt/ai-plan/VERSION; \
    node /opt/ai-plan/src/plan.mjs --help >/dev/null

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
     deploy/container/install-bridge.sh deploy/container/install-provider.sh deploy/container/install-tools.sh \
     deploy/container/agent-session.sh deploy/container/last-session.py deploy/container/workspace-sync.sh deploy/container/mp-clone.sh \
     deploy/container/provider-hosts.sh deploy/container/statusline.sh deploy/container/timers.sh deploy/container/timers.py /opt/aia-bot/
COPY deploy/container/managed-settings.json /opt/aia-bot/managed-settings.json
COPY deploy/container/services.default.conf /opt/aia-bot/services.default.conf
RUN chown -R root:root /opt/aia /opt/aia-bot /opt/aia-plugin \
 && chmod -R go-w /opt/aia /opt/aia-bot /opt/aia-plugin \
 && chmod 755 /opt/aia/bin/* /opt/aia-bot/*.sh \
 && for b in aia aia-hook claude-compat claude-deepseek claude-capped; do ln -s "/opt/aia/bin/$b" "/usr/local/bin/$b"; done \
 && ln -s /opt/aia-bot/mp-clone.sh /usr/local/bin/mp-clone \
 && printf '%s\n' '#!/bin/sh' '# no browser here: the viewer'"'"'s terminal (the panel) opens a clicked link; without this command Claude Code' \
      '# reports "Could not open your browser" for the same click' 'exit 0' > /usr/local/bin/xdg-open && chmod 755 /usr/local/bin/xdg-open \
 && echo "${AIA_BOT_PERMISSIONS}" > /opt/aia-bot/default-permissions \
 && git config --system --add safe.directory /opt/workspace \
 && mkdir -p /etc/claude-code /etc/aia-bot /var/lib/aia /var/lib/aimost \
 && chown agent:agent /var/lib/aia /var/lib/aimost \
 && AIA_BOT_PERMISSIONS=bypass /opt/aia-bot/install-settings.sh   # placeholder file; allowlist needs the command list, so the entrypoint writes the real one at start

# the ai-most state (inbox, cursors, question registry) is a volume of its own, for every process in the container (also docker exec)
ENV AIA_BOT_ROLE=agent AIMOST_STATE_DIR=/var/lib/aimost AI_PLAN_HOME=/opt/ai-plan
WORKDIR /home/agent
ENTRYPOINT ["/usr/bin/tini", "--", "/opt/aia-bot/entrypoint.sh"]
CMD ["supervise"]
