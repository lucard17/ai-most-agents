#!/usr/bin/env bash
# The aia skills in the image: /opt/aia-plugin has the skills and a manifest and no hooks, is root-owned and not writable by the agent;
# the managed settings carry each aia hook once; the agent session loads the plugin; the context variables of the container reach claude.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
check "/opt/aia-plugin has every skill of the repository" drun -- sh -c 'for s in home pre-compact self-compact self-restart session-config wake-up; do [ -f /opt/aia-plugin/skills/$s/SKILL.md ] || exit 1; done; jq -e .name /opt/aia-plugin/.claude-plugin/plugin.json'
check "/opt/aia-plugin has no hooks and no code" drun -- sh -c '[ ! -e /opt/aia-plugin/hooks ] && [ ! -e /opt/aia-plugin/bin ] && [ ! -e /opt/aia-plugin/src ] && ! jq -e ".hooks" /opt/aia-plugin/.claude-plugin/plugin.json'
check "/opt/aia-plugin is root-owned and not writable by the agent" drun --user agent -- sh -c '[ "$(stat -c %U /opt/aia-plugin/skills/self-compact/SKILL.md)" = root ] && ! touch /opt/aia-plugin/x 2>/dev/null && ! (echo x >> /opt/aia-plugin/skills/self-compact/SKILL.md) 2>/dev/null'
# a hook command listed once per event: the aia and ai-most hooks come from /opt/aia and /opt/aimost, the plugins add none
check "managed settings: no hook command twice, none from a plugin directory" drun -- sh -c '/opt/aia-bot/install-settings.sh 2>/dev/null; [ -z "$(jq -r ".hooks | to_entries[] | .key as \$e | [.value[].hooks[].command] | group_by(.) | map(select(length > 1)) | .[][] | \$e + \" \" + .\"" /etc/claude-code/managed-settings.json)" ] && ! jq -r "[.hooks[][].hooks[].command] | .[]" /etc/claude-code/managed-settings.json | grep -q "plugin" && jq -e "[.hooks[][].hooks[].command] | map(select(test(\"aia-hook budget\"))) | length == 1" /etc/claude-code/managed-settings.json'

# the agent session with a fake claude: the plugin directories on its command line, the context variables in its environment
d=$(tmpdir); mkdir "$d/conf" "$d/secrets"
printf 'deepseek-key agent\n' > "$d/conf/secrets.conf"; printf 'tok-xyz' > "$d/secrets/deepseek-key"
cat > "$d/claude-fake" <<'FAKE'
#!/bin/sh
{ echo "args=$*"; echo "win=${CLAUDE_CODE_MAX_CONTEXT_TOKENS:-unset}"; echo "tiers=${AIA_CONTEXT_TIERS:-unset}"; echo "ac=${CLAUDE_AUTOCOMPACT_PCT_OVERRIDE:-unset}"
  echo "other=${NOT_PASSED:-none}"; } > /tmp/claude.out
sleep 5
FAKE
chmod 755 "$d/claude-fake"
sess='/opt/aia-bot/install-secrets.sh && /opt/aia-bot/install-settings.sh && chown agent /var/lib/aia && (/opt/aia-bot/run-as.sh agent -- /opt/aia-bot/agent-session.sh >/tmp/sess.log 2>&1 &) ; sleep 6; cat /tmp/claude.out'
out=$(drun -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -v "$d/claude-fake:/usr/local/bin/claude:ro" \
  -e AIA_BOT_ROLE=alice -e CLAUDE_CODE_MAX_CONTEXT_TOKENS=200000 -e AIA_CONTEXT_TIERS="50 70 80" -e CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=80 -e NOT_PASSED=leak -- bash -c "$sess" 2>&1)
case "$out" in *"--plugin-dir /opt/aimost-plugin"*"--plugin-dir /opt/aia-plugin"*) ok "claude is started with both plugin directories" ;; *) fail "plugin dirs: $out" ;; esac
case "$out" in *win=200000*) ok "CLAUDE_CODE_MAX_CONTEXT_TOKENS reaches claude" ;; *) fail "window: $out" ;; esac
case "$out" in *"tiers=50 70 80"*) ok "AIA_CONTEXT_TIERS reaches claude" ;; *) fail "tiers: $out" ;; esac
case "$out" in *ac=80*) ok "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE reaches claude" ;; *) fail "autocompact: $out" ;; esac
case "$out" in *other=none*) ok "another container variable still does not" ;; *) fail "leak: $out" ;; esac
out=$(drun -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -v "$d/claude-fake:/usr/local/bin/claude:ro" -e AIA_BOT_ROLE=alice -- bash -c "$sess" 2>&1)
case "$out" in *win=unset*tiers=unset*ac=unset*) ok "without the variables nothing is set" ;; *) fail "unset: $out" ;; esac
exit "$FAILED"
