#!/usr/bin/env bash
# Allow-list mode: managed settings generated at start from the command list; dontAsk, no bypass, everything else refused.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir); mkdir "$d/conf"
cp "$ROOT/deploy/container/commands.allow.example" "$d/conf/commands.allow"
V=(-v "$d/conf:/etc/aia-bot:ro" -e AIA_BOT_PERMISSIONS=allowlist)
S=/etc/claude-code/managed-settings.json

check "the example list: dontAsk, tools and Bash rules, nothing broader" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && jq -e '.permissions.defaultMode == \"dontAsk\" and .permissions.allow == [\"Read\",\"Glob\",\"Grep\",\"Bash(/opt/workspace/scripts/*)\",\"Bash(aipb:*)\"]' $S"
check "no bypass anywhere, web tools and path escapes denied" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && ! grep -qi bypass $S && jq -e '(.permissions.deny | index(\"WebFetch\")) and (.permissions.deny | index(\"WebSearch\")) and (.permissions.deny | index(\"Bash(*../*)\"))' $S"
check "no bare Bash, Edit or Write allow rule" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && jq -e '(.permissions.allow | index(\"Bash\") | not) and (.permissions.allow | index(\"Edit\") | not) and (.permissions.allow | index(\"Write\") | not)' $S"
check "the env of the base settings is kept" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && jq -e '.env.DISABLE_AUTOUPDATER == \"1\"' $S"
check "settings are root-owned 644, the agent cannot edit them" drun "${V[@]}" --user root -- sh -c "/opt/aia-bot/install-settings.sh && [ \"\$(stat -c %U:%a $S)\" = root:644 ] && ! su agent -s /bin/sh -c 'echo {} > $S'"
check "the launcher gets no-bypass in this mode" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && /opt/aia-bot/run-as.sh agent -- env | grep -q '^DEEPSEEK_NO_BYPASS=1\$'"
check "the same entries with blanks and comments give the same rules" drun "${V[@]}" -- sh -c "printf '  aipb  \n# note\n\n' > /tmp/l && AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh && jq -e '.permissions.allow == [\"Bash(aipb:*)\"]' $S"

check "a missing command list is an error" drun -e AIA_BOT_PERMISSIONS=allowlist -- sh -c '! /opt/aia-bot/install-settings.sh'
check "an empty command list is an error" drun "${V[@]}" -- sh -c "printf '# nothing\n' > /tmp/l && ! AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh"
check "an entry with parentheses is refused" drun "${V[@]}" -- sh -c "printf 'ls)\n' > /tmp/l && ! AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh"
check "a failed generation keeps the previous settings file" drun "${V[@]}" -- sh -c "/opt/aia-bot/install-settings.sh && printf '' > /tmp/l && ! AIA_BOT_COMMANDS_ALLOW=/tmp/l /opt/aia-bot/install-settings.sh && jq -e '.permissions.allow | length == 5' $S"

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
