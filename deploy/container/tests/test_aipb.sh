#!/usr/bin/env bash
# Playbooks (aipb) in the image: the CLI at the pinned sha, root-owned; the skill plugin without hooks; a role that opts in
# (conf/aipb.conf has AIPB=1) gets the ai-most plugin link, PLUGINS, the api-plugins line, the config copied 600 and the skill
# directory on claude's command line; a role without it gets none of them.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image

# ---- the image -------------------------------------------------------------------------------------------------------------
want=$(sed -n 's/^ARG AIPB_COMMIT=//p' "$ROOT/deploy/container/Dockerfile")
check "the Dockerfile pins ai-playbooks by a full sha" sh -c "echo '$want' | grep -qE '^[0-9a-f]{40}\$'"
check "the image has aipb at the pinned sha" drun -- sh -c "[ \"\$(cut -d' ' -f2 /opt/aipb/VERSION)\" = $want ]"
check "aipb runs as the agent" drun --user agent -- aipb --help
check "aipb and its plugin are root-owned and the agent cannot change them" drun --user agent -- sh -c '[ "$(stat -c %U /opt/aipb/contrib/aimost/playbooks.py)" = root ] && ! touch /opt/aipb/x 2>/dev/null && ! touch /opt/aipb/src/aipb/x 2>/dev/null && ! touch /opt/aipb-plugin/x 2>/dev/null'
check "the skill plugin has the playbook skill and a manifest, no hooks and no code" drun -- sh -c '[ -f /opt/aipb-plugin/skills/playbook/SKILL.md ] && jq -e .name /opt/aipb-plugin/.claude-plugin/plugin.json && [ ! -e /opt/aipb-plugin/hooks ] && [ ! -e /opt/aipb-plugin/bin ] && [ ! -e /opt/aipb-plugin/src ]'

# ---- install-bridge.sh: opt-in or nothing -----------------------------------------------------------------------------------
d=$(tmpdir); mkdir -p "$d/secrets"
printf 'k' > "$d/secrets/deepseek-key"; printf 'bot-tok-111' > "$d/secrets/bot-token"; printf 'edge-sec-222\n' > "$d/secrets/edge-secret"
sed -e 's/^SESSIONS=.*/SESSIONS=alice/' -e 's/:alice-helper/:alice/g' "$ROOT/deploy/container/connection.env.example" > "$d/template.env"
# mkconf <name> [AIPB line]: a conf directory with the template; with the second argument also aipb.conf and the config of aipb
mkconf() {
  mkdir -p "$d/$1/aimost" "$d/$1/ai-playbooks"
  printf 'deepseek-key agent\nbot-token agent optional\nedge-secret agent optional\n' > "$d/$1/secrets.conf"
  printf 'localhost\n' > "$d/$1/allowlist.txt"; cp "$d/template.env" "$d/$1/connection.env"
  printf '{"playbook": {"bot": "alice", "owner": "bob"}}\n' > "$d/$1/ai-playbooks/config.json"
  [ -z "${2:-}" ] || printf '# playbooks\n%s\n' "$2" > "$d/$1/aipb.conf"
  return 0
}
mkconf on 'AIPB=1'; mkconf off; mkconf zero 'AIPB=0'
run() {   # <conf dir> <shell commands after the start>
  drun -v "$d/$1:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -e AIA_BOT_ROLE=alice -e AIA_BOT_CONNECTION=main -- sh -c \
    "/opt/aia-bot/install-secrets.sh && /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-bridge.sh >/dev/null 2>&1; $2"
}
out=$(run on 'cd /home/agent/.config; readlink aimost/plugins/playbooks.py; stat -c "%U:%a %n" ai-playbooks/config.json aimost/api-plugins; cat aimost/api-plugins; grep -E "^PLUGINS" aimost/connections/main.env; cat ai-playbooks/config.json' 2>&1)
case "$out" in *"/opt/aipb/contrib/aimost/playbooks.py"*) ok "an opt-in role: plugins/playbooks.py links to the copy in /opt/aipb" ;; *) fail "plugin link: $out" ;; esac
case "$out" in *"agent:600 ai-playbooks/config.json"*) ok "an opt-in role: config.json is copied, 600, the agent's" ;; *) fail "config rights: $out" ;; esac
case "$out" in *$'\nai-playbooks\n'*) ok "an opt-in role: api-plugins names ai-playbooks" ;; *) fail "api-plugins: $out" ;; esac
case "$out" in *"PLUGINS_OFF=gitlab"*"PLUGINS=playbooks"*) ok "an opt-in role: the connection has PLUGINS=playbooks (the template has none)" ;; *) fail "PLUGINS: $out" ;; esac
case "$out" in *'"owner": "bob"'*) ok "an opt-in role: the config is the operator's file" ;; *) fail "config content: $out" ;; esac
check "an opt-in role: aimost loads the plugin from the link" run on 'su agent -s /bin/sh -c "HOME=/home/agent aimost plugins" 2>&1 | grep -q playbooks'
mkdir -p "$d/with"; mkconf with 'AIPB=1'; printf 'PLUGINS=telegram,health\n' >> "$d/with/connection.env"
check "an opt-in role with PLUGINS in the template: playbooks is added to it" run with 'grep -qx "PLUGINS=telegram,health,playbooks" /home/agent/.config/aimost/connections/main.env'
mkconf has 'AIPB=1'; printf 'PLUGINS=playbooks\n' >> "$d/has/connection.env"
check "a template that already lists playbooks gets no second line" run has '[ "$(grep -c "^PLUGINS=" /home/agent/.config/aimost/connections/main.env)" = 1 ]'
mkconf own 'AIPB=1'; printf 'peer-tools\n' > "$d/own/aimost/api-plugins"
check "an api-plugins from conf/aimost with other lines keeps them and gains ai-playbooks" run own 'grep -qx peer-tools /home/agent/.config/aimost/api-plugins && grep -qx ai-playbooks /home/agent/.config/aimost/api-plugins'

for c in off zero; do
  out=$(run "$c" 'cd /home/agent/.config; ls -A; ls -A aimost; [ ! -e aimost/plugins/playbooks.py ] && [ ! -e aimost/api-plugins ] && [ ! -e ai-playbooks ] && ! grep -q playbooks aimost/connections/main.env && echo none-of-them' 2>&1)
  case "$out" in *none-of-them*) ok "a role without AIPB=1 ($c): no link, no api-plugins, no config, no PLUGINS line" ;; *) fail "role $c got something: $out" ;; esac
done
# taking AIPB=1 away removes what the earlier start laid down
check "dropping AIPB=1 removes the link and the api-plugins file the earlier start made" drun -v "$d/off:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -e AIA_BOT_ROLE=alice -- sh -c \
  "mkdir -p /home/agent/.config/aimost/plugins && ln -s /opt/aipb/contrib/aimost/playbooks.py /home/agent/.config/aimost/plugins/playbooks.py && echo ai-playbooks > /home/agent/.config/aimost/api-plugins && chown -R agent /home/agent && /opt/aia-bot/install-secrets.sh && /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-bridge.sh >/dev/null 2>&1; [ ! -e /home/agent/.config/aimost/plugins/playbooks.py ] && [ ! -e /home/agent/.config/aimost/api-plugins ]"

# ---- agent-session.sh: the skill directory only for a role that opts in --------------------------------------------------------
cat > "$d/claude-fake" <<'FAKE'
#!/bin/sh
echo "args=$*" > /tmp/claude.out
sleep 5
FAKE
chmod 755 "$d/claude-fake"
sess='/opt/aia-bot/install-secrets.sh && /opt/aia-bot/install-settings.sh && chown agent /var/lib/aia && (/opt/aia-bot/run-as.sh agent -- /opt/aia-bot/agent-session.sh >/tmp/sess.log 2>&1 &) ; sleep 6; cat /tmp/claude.out'
for c in on off; do
  out=$(drun -v "$d/$c:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -v "$d/claude-fake:/usr/local/bin/claude:ro" -e AIA_BOT_ROLE=alice -- bash -c "$sess" 2>&1)
  case "$c:$out" in
    on:*"--plugin-dir /opt/aipb-plugin"*) ok "an opt-in role: claude is started with the playbook skill directory" ;;
    off:*"aipb-plugin"*) fail "a role without opt-in got the playbook skill: $out" ;;
    off:*"--plugin-dir /opt/aia-plugin"*) ok "a role without opt-in: no playbook skill directory" ;;
    *) fail "session $c: $out" ;;
  esac
done
exit "$FAILED"
