# One agent role in a container: Claude Code on the DeepSeek provider, an outbound firewall, secrets by owner.
# Build from the repository root:  docker build -f deploy/container/Dockerfile -t aia-bot:latest .
FROM ubuntu:24.04

ARG CLAUDE_CODE_VERSION=2.1.345
# bypass | dontAsk | allowlist - the permission mode written into the managed settings (can be overridden per container at run time)
ARG AIA_BOT_PERMISSIONS=bypass

SHELL ["/bin/bash", "-o", "pipefail", "-c"]
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates curl git jq tini tmux iptables dnsutils libc-bin python3 util-linux procps \
 && rm -rf /var/lib/apt/lists/*

# unprivileged users: agent runs the role, bridge runs the chat bridge (it never sees the agent's token)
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

# the aia engine (stdlib Python) and the launcher; claude-capped is a stand-in: the container's memory limit does its job
COPY src/aia /opt/aia/src/aia
COPY bin/aia bin/aia-hook bin/claude-deepseek /opt/aia/bin/
COPY deploy/container/bin/claude-capped /opt/aia/bin/claude-capped
COPY deploy/container/entrypoint.sh deploy/container/init-firewall.sh deploy/container/supervise.sh \
     deploy/container/run-as.sh deploy/container/install-secrets.sh deploy/container/install-settings.sh \
     deploy/container/agent-session.sh deploy/container/workspace-sync.sh /opt/aia-bot/
COPY deploy/container/managed-settings.json /opt/aia-bot/managed-settings.json
COPY deploy/container/services.default.conf /opt/aia-bot/services.default.conf
RUN chown -R root:root /opt/aia /opt/aia-bot \
 && chmod -R go-w /opt/aia /opt/aia-bot \
 && chmod 755 /opt/aia/bin/* /opt/aia-bot/*.sh \
 && for b in aia aia-hook claude-deepseek claude-capped; do ln -s "/opt/aia/bin/$b" "/usr/local/bin/$b"; done \
 && echo "${AIA_BOT_PERMISSIONS}" > /opt/aia-bot/default-permissions \
 && git config --system --add safe.directory /opt/workspace \
 && mkdir -p /etc/claude-code /etc/aia-bot /var/lib/aia \
 && chown agent:agent /var/lib/aia \
 && AIA_BOT_PERMISSIONS=bypass /opt/aia-bot/install-settings.sh   # placeholder file; allowlist needs the command list, so the entrypoint writes the real one at start

ENV AIA_BOT_ROLE=agent
WORKDIR /home/agent
ENTRYPOINT ["/usr/bin/tini", "--", "/opt/aia-bot/entrypoint.sh"]
CMD ["supervise"]
