#!/usr/bin/env bash
# Allow-list mode: managed settings generated at start from the command list; dontAsk, no bypass, everything else refused.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir); mkdir "$d/conf"
cp "$ROOT/deploy/container/commands.allow.example" "$d/conf/commands.allow"
V=(-v "$d/conf:/etc/aia-bot:ro" -e AIA_BOT_PERMISSIONS=allowlist)
S=/etc/claude-code/managed-settings.json

check "the example list: dontAsk, tools and Bash rules, nothing broader" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && jq -e '.permissions.defaultMode == \"dontAsk\" and .permissions.allow == [\"Read\",\"Glob\",\"Grep\",\"Bash(/opt/workspace/scripts/*)\",\"Bash(aipb:*)\"]' $S"
check "allowlist mode leaves out the rm-home hook (it allows past the list); the other hooks stay" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && ! grep -q 'aia-hook rm-home' $S && grep -q 'aia-hook bash-lint' $S && jq -e '(.hooks.PreToolUse | length) > 0' $S"
check "the other modes keep the rm-home hook" drun -e AIA_BOT_PERMISSIONS=dontAsk -- sh -c "/opt/aia-bot/install-settings.sh && grep -q 'aia-hook rm-home' $S"
check "no bypass anywhere, web tools and path escapes denied" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && ! grep -q bypassPermissions $S && jq -e '(.permissions.deny | index(\"WebFetch\")) and (.permissions.deny | index(\"WebSearch\")) and (.permissions.deny | index(\"Bash(*../*)\"))' $S"
check "no bare Bash, Edit or Write allow rule" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && jq -e '(.permissions.allow | index(\"Bash\") | not) and (.permissions.allow | index(\"Edit\") | not) and (.permissions.allow | index(\"Write\") | not)' $S"
check "the env of the base settings is kept" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && jq -e '.env.DISABLE_AUTOUPDATER == \"1\"' $S"
check "settings are root-owned 644, the agent cannot edit them" drun "${V[@]}" --user root -- sh -c "/opt/aia-bot/install-settings.sh && [ \"\$(stat -c %U:%a $S)\" = root:644 ] && ! su agent -s /bin/sh -c 'echo {} > $S'"
check "the launcher gets no-bypass in this mode" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && /opt/aia-bot/run-as.sh agent -- env | grep -q '^DEEPSEEK_NO_BYPASS=1\$'"
check "the same entries with blanks and comments give the same rules" drun "${V[@]}" -- sh -c "printf '  aipb  \n# note\n\n' > /tmp/l && AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh && jq -e '.permissions.allow == [\"Bash(aipb:*)\"]' $S"

check "a missing command list is an error" drun -e AIA_BOT_PERMISSIONS=allowlist -- sh -c '! /opt/aia-bot/install-settings.sh'
check "an empty command list is an error" drun "${V[@]}" -- sh -c "printf '# nothing\n' > /tmp/l && ! AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh"
check "an entry with parentheses is refused" drun "${V[@]}" -- sh -c "printf 'ls)\n' > /tmp/l && ! AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh"
check "a failed generation keeps the previous settings file" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && printf '' > /tmp/l && ! AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh && jq -e '.permissions.allow | length == 5' $S"

check "managed rules and hooks only, bypass disabled" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && jq -e '.allowManagedPermissionRulesOnly == true and .allowManagedHooksOnly == true and .permissions.disableBypassPermissionsMode == \"disable\"' $S"
check "user settings left in the agent home are removed at start" drun "${V[@]}" -e AIA_BOT_AGENT_HOME=/tmp/h -- sh -c "mkdir -p /tmp/h/.claude && echo '{\"permissions\":{\"defaultMode\":\"bypassPermissions\"}}' > /tmp/h/.claude/settings.json && echo '{}' > /tmp/h/.claude/settings.local.json && echo keep > /tmp/h/.claude/other && /opt/aia-bot/install-settings.sh && [ ! -e /tmp/h/.claude/settings.json ] && [ ! -e /tmp/h/.claude/settings.local.json ] && [ -e /tmp/h/.claude/other ]"
check "dontAsk and bypass modes leave the home settings alone" drun -e AIA_BOT_AGENT_HOME=/tmp/h -e AIA_BOT_PERMISSIONS=dontAsk -- sh -c "mkdir -p /tmp/h/.claude && echo '{}' > /tmp/h/.claude/settings.json && /opt/aia-bot/install-settings.sh && [ -e /tmp/h/.claude/settings.json ]"
refuse() {   # refuse "<name>" "<line>": the generator must stop on this entry
  check "refused: $1" drun "${V[@]}" -- sh -c "printf '%s\n' 'Read' '$2' > /tmp/l && ! AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh"
}
refuse "bare Edit" Edit; refuse "bare Write" Write; refuse "NotebookEdit" NotebookEdit; refuse "MultiEdit" MultiEdit
refuse "bare Bash" Bash; refuse "a lone star" '*'; refuse "a double star" '**'; refuse "a shell" bash; refuse "an interpreter" python3
refuse "a star path outside /opt" '/etc/*'; refuse "a star path directly in /opt" '/opt/*'; refuse "a star in the name directory" '/opt/*/x'
refuse "a star path with .." '/opt/ws/../../etc/*'; refuse "a star not at the end" '/opt/ws/*/run'; refuse "a star path with a space" '/opt/ws/a b/*'
refuse "an empty star path" '/opt/ws/*'
refuse "an unknown tool-like word" Foo
check "an absolute script path without a star is a plain Bash rule" drun "${V[@]}" -- sh -c "printf '/opt/ws/scripts/run.sh\n' > /tmp/l && AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh && jq -e '.permissions.allow == [\"Bash(/opt/ws/scripts/run.sh:*)\"]' $S"

# the whole entrypoint: allowlist mode comes up (one-shot), and the generated file is what the agent runs under
net=$(newname net); NETS+=("$net"); docker network create "$net" >/dev/null
s=$(newname srv); CONTAINERS+=("$s")
docker run -d --rm --name "$s" --network "$net" --network-alias ok.test --entrypoint "" "$IMAGE" sh -c 'mkdir /tmp/w && cd /tmp/w && echo hi > index.html && exec python3 -m http.server 8080' >/dev/null
printf 'ok.test:8080\n' > "$d/conf/allowlist.txt"; printf 'deepseek-key agent\n' > "$d/conf/secrets.conf"
mkdir "$d/secrets"; printf 'k' > "$d/secrets/deepseek-key"; sleep 2
C=(--network "$net" --cap-add NET_ADMIN --cap-add NET_RAW -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -e AIA_BOT_PERMISSIONS=allowlist)
out=$(drun "${C[@]}" -- /opt/aia-bot/entrypoint.sh exec sh -c "jq -c .permissions.allow $S; env | grep NO_BYPASS" 2>&1)
case "$out" in *'"Bash(aipb:*)"'*DEEPSEEK_NO_BYPASS=1*) ok "entrypoint: allowlist settings in place, agent runs without bypass" ;; *) fail "entrypoint allowlist: $out" ;; esac
check "entrypoint refuses to start in allowlist mode without the list" drun "${C[@]}" -- sh -c 'rm -f /nonexistent; ! AIA_BOT_COMMANDS_ALLOW=/nonexistent /opt/aia-bot/entrypoint.sh exec true'
exit "$FAILED"
