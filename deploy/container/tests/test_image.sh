#!/usr/bin/env bash
# The image: claude and the managed settings are root-owned and the agent cannot change them.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
check "claude --version runs" drun -- claude --version
check "claude is owned by root" drun -- sh -c '[ "$(stat -c %U:%a /opt/claude/claude)" = root:755 ]'
check "the agent cannot write the claude binary" drun --user agent -- sh -c '! (echo x >> /opt/claude/claude) 2>/dev/null && [ ! -w /opt/claude/claude ]'
check "the agent cannot replace /opt/claude" drun --user agent -- sh -c '! rm -f /opt/claude/claude 2>/dev/null; [ -e /opt/claude/claude ]'
check "the agent cannot replace the symlink in /usr/local/bin" drun --user agent -- sh -c '! ln -sf /bin/true /usr/local/bin/claude 2>/dev/null'
check "managed settings: root, 644" drun -- sh -c '[ "$(stat -c %U:%a /etc/claude-code/managed-settings.json)" = root:644 ]'
check "managed settings: env and bypass mode" drun -- sh -c 'jq -e ".env.DISABLE_AUTOUPDATER == \"1\" and .env.CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC == \"1\" and .permissions.defaultMode == \"bypassPermissions\"" /etc/claude-code/managed-settings.json'
check "managed settings: the status line is the image's script" drun -- sh -c 'jq -e ".statusLine.command == \"bash /opt/aia-bot/statusline.sh\"" /etc/claude-code/managed-settings.json >/dev/null'
check "the status line prints the model and a context bar" drun --user agent -- sh -c 'out=$(echo "{\"model\":{\"display_name\":\"M1\"},\"context_window\":{\"used_percentage\":55.5}}" | bash /opt/aia-bot/statusline.sh); case "$out" in *M1*"███████████░░░░░░░░░"*55%*) true ;; *) echo "got: $out"; false ;; esac'
check "the status line shows the limits of a Claude subscription, the week with its reset" drun --user agent -e TZ=UTC -- sh -c 'out=$(echo "{\"model\":{\"display_name\":\"M1\"},\"context_window\":{\"used_percentage\":5},\"rate_limits\":{\"five_hour\":{\"used_percentage\":3.4},\"seven_day\":{\"used_percentage\":91,\"resets_at\":0}}}" | bash /opt/aia-bot/statusline.sh | sed "s/\x1b\[[0-9]*m//g"); [ "$out" = "M1  [█░░░░░░░░░░░░░░░░░░░] 5% · 5h 3% · 7d 91% (resets Thu 00:00)" ] || { echo "got: $out"; false; }'
check "a clicked link: xdg-open is there and quiet; column is there" drun --user agent -- sh -c '[ -z "$(xdg-open https://example.com 2>&1)" ] && command -v column'
check "psql and pg_dump are there (read-only database checks of the roles)" drun --user agent -- sh -c 'psql --version && pg_dump --version'
check "the status line without a percentage prints just the model" drun --user agent -- sh -c 'echo "{\"model\":{\"display_name\":\"M1\"}}" | bash /opt/aia-bot/statusline.sh | grep -q M1'
check "the agent cannot edit the managed settings" drun --user agent -- sh -c '! (echo {} > /etc/claude-code/managed-settings.json) 2>/dev/null && ! rm -f /etc/claude-code/managed-settings.json 2>/dev/null'
check "dontAsk mode: no web tools, strict mode" drun -e AIA_BOT_PERMISSIONS=dontAsk -- sh -c '/opt/aia-bot/install-settings.sh && jq -e ".permissions.defaultMode == \"dontAsk\" and (.permissions.deny | index(\"WebFetch\"))" /etc/claude-code/managed-settings.json'
check "a bad mode is refused" drun -e AIA_BOT_PERMISSIONS=whatever -- sh -c '! /opt/aia-bot/install-settings.sh'
check "aia and claude-deepseek are on PATH" drun --user agent -- sh -c 'aia --help >/dev/null && command -v claude-deepseek claude-capped aia-hook'
check "node (v24), glab (1.53.0), ssh and ai-plan are in the image" drun --user agent -- sh -c 'node --version | grep -q "^v24\." && glab --version | grep -q "1.53.0" && ssh -V 2>&1 | grep -qi openssh && AI_PLAN_HOME=/opt/ai-plan node /opt/ai-plan/src/plan.mjs --help >/dev/null && command -v mp-clone'
check "ai-plan and the pinned VERSION files are root-owned and not writable by the agent" drun --user agent -- sh -c '! touch /opt/ai-plan/x 2>/dev/null && [ -s /opt/ai-plan/VERSION ] && [ -s /opt/aimost/VERSION ] && [ ! -w /opt/ai-plan/src/plan.mjs ]'
check "the engine files are not writable by the agent" drun --user agent -- sh -c '! touch /opt/aia/src/aia/x 2>/dev/null && ! touch /opt/aia-bot/x 2>/dev/null'
# the build default may be allowlist: the command list is mounted at run time, so the build must not need it
check "build with AIA_BOT_PERMISSIONS=allowlist succeeds" sh -c "docker build -q ${HTTPS_PROXY:+--network host --build-arg HTTPS_PROXY=$HTTPS_PROXY --build-arg HTTP_PROXY=${HTTP_PROXY:-$HTTPS_PROXY}} --build-arg AIA_BOT_PERMISSIONS=allowlist -f '$ROOT/deploy/container/Dockerfile' -t ${IMAGE}-al '$ROOT' && docker rmi ${IMAGE}-al"
exit "$FAILED"
