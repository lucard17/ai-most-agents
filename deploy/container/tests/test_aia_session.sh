#!/usr/bin/env bash
# The aia skills at work in the container, with the real Claude Code binary and a stand-in model endpoint (fixtures/fake_model.py): the session
# runs in tmux on the container's socket. What a Bash tool call of the session would do is imitated by `docker exec` with the session's id and
# tmux variables (and a forced tmux adapter: the exec has no tmux ancestor); the Stop hook, the typing into the pane and the restart are real.
#   1. /self-compact: `aia compact request` -> after the turn ends the Stop hook types `/compact ...` and then the wake-up into the pane
#   2. /self-restart: `aia restart self` -> /exit, the same conversation comes back (--resume) in the same pane, then /wake-up;
#      the context variables of the container are still in the new process; the supervisor did not start a second session
#   3. claude exits for good (not a restart) -> the supervisor starts the agent service again
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir); mkdir -p "$d/conf" "$d/secrets" "$d/home/.claude/agents"
printf 'localhost\n' > "$d/conf/allowlist.txt"; printf 'deepseek-key agent\n' > "$d/conf/secrets.conf"; printf 'k-ds' > "$d/secrets/deepseek-key"
printf -- '---\nname: alice-def\ndescription: test role\n---\nYou are a test role.\n' > "$d/home/.claude/agents/alice-def.md"   # the definition has a name of its own (AIA_BOT_AGENT)
docker run --rm -v "$d/home:/h" --entrypoint "" "$IMAGE" chown -R 1000:1000 /h
c=$(newname sess); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice -e AIA_BOT_AGENT=alice-def -e DEEPSEEK_BASE_URL=http://127.0.0.1:8099 -e AIA_BOT_PANE_GRACE=8 \
  -e CLAUDE_CODE_MAX_CONTEXT_TOKENS=200000 -e AIA_CONTEXT_TIERS="50 70 80" -e CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=80 \
  -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -v "$d/home:/home/agent" -v "$HERE/fixtures/fake_model.py:/opt/fake_model.py:ro" "$IMAGE" >/dev/null
A() { docker exec -u agent "$c" "$@"; }
T() { A tmux -S /var/lib/aia/tmux.sock "$@"; }
pane() { T capture-pane -p -t agents:alice 2>/dev/null; }
docker exec -d -u agent "$c" python3 /opt/fake_model.py 8099
sid() { A sh -c 'claude agents --json 2>/dev/null | jq -r ".[0].sessionId // empty"'; }
status() { A sh -c 'claude agents --json 2>/dev/null | jq -r ".[0].status // empty"'; }
wait_for() { local n=$1; shift; for _ in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
idle() { [ "$(status)" = idle ]; }
wait_for 60 idle || { fail "the session did not come up: $(docker logs "$c" 2>&1 | tail -5)"; exit 1; }
SID=$(sid)
T send-keys -t agents:alice 'hello' Enter
wait_for 30 sh -c "docker exec -u agent $c grep -q custom-title \$(docker exec -u agent $c sh -c 'ls /home/agent/.claude/projects/*/*.jsonl')" && ok "the session answers (stand-in model) and names its transcript" || fail "no transcript title"
wait_for 30 idle
# the session's Bash tool: its id, tmux variables, the forced adapter
A sh -c 'mkdir -p /tmp/cfg /home/agent/homes/alice; echo "{\"terminal\":{\"adapter\":\"tmux\"}}" > /tmp/cfg/config.json; echo "# ctx" > /home/agent/homes/alice/context.md'
TM=$(A sh -c "tr '\0' '\n' < /proc/\$(claude agents --json | jq -r '.[0].pid')/environ | grep '^TMUX=' | cut -d= -f2-")
S() { A env CLAUDE_CODE_SESSION_ID="$SID" TMUX="$TM" TMUX_PANE=%0 AIA_CONFIG_HOME=/tmp/cfg "$@"; }
S aia home set /home/agent/homes/alice >/dev/null && ok "/home: the home is pinned in the home volume" || fail "home set"

# 1. self-compact
out=$(S aia compact request "pointers only: home /home/agent/homes/alice" 2>&1)
case "$out" in *"request accepted"*) ok "aia compact request is accepted in a tmux pane on the container's socket" ;; *) fail "compact request: $out" ;; esac
T send-keys -t agents:alice 'next turn' Enter
compacted() { pane | grep -q '/compact pointers only' && pane | grep -q 'wake-up pointers only'; }
wait_for 40 compacted && ok "after the turn the Stop hook typed /compact and then the wake-up into the pane" || fail "no /compact in the pane: $(pane | tail -8)"
wait_for 40 idle

# 2. self-restart
pid1=$(A claude agents --json | jq -r '.[0].pid')
out=$(S aia restart self 2>&1)
case "$out" in *"request accepted"*) ok "aia restart self is accepted" ;; *) fail "restart self: $out" ;; esac
T send-keys -t agents:alice 'again' Enter
restarted() { [ "$(A claude agents --json | jq -r '.[0].pid')" != "$pid1" ] && idle && pane | grep -q 'wake-up'; }
wait_for 90 restarted && ok "the session came back in the same pane with a new process and the wake-up" || fail "no restart: $(A tail -5 /home/agent/.local/state/ai-most-agents/restart.log; pane | tail -6)"
[ "$(sid)" = "$SID" ] && ok "it is the same conversation (same session id, --resume)" || fail "session id changed: $(sid)"
pid2=$(A claude agents --json | jq -r '.[0].pid')
env2=$(A sh -c "tr '\0' '\n' < /proc/$pid2/environ")
case "$env2" in *CLAUDE_CODE_MAX_CONTEXT_TOKENS=200000*AIA_CONTEXT_TIERS=*|*AIA_CONTEXT_TIERS=*CLAUDE_CODE_MAX_CONTEXT_TOKENS=200000*) ok "the window and thresholds are in the restarted process" ;; *) fail "env after restart: $env2" ;; esac
case "$env2" in *CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=80*) ok "the autocompact threshold is in the restarted process" ;; *) fail "no autocompact var after restart" ;; esac
[ "$(docker logs "$c" 2>&1 | grep -c 'start agent')" = 1 ] && ok "the supervisor did not start a second session" || fail "agent service restarted: $(docker logs "$c" 2>&1 | tail -4)"

# 3. claude gone for good: the pane keeps a shell, the session counts as exited after the grace time
T send-keys -t agents:alice '/exit' Enter
again() { [ "$(docker logs "$c" 2>&1 | grep -c 'start agent')" -ge 2 ]; }
wait_for 60 again && ok "after /exit the supervisor starts the agent service again" || fail "no restart after exit: $(docker logs "$c" 2>&1 | tail -4)"
# 4. a restart of the container goes on with the same conversation; one that does not come up gives way to a new one
same() { [ "$(sid)" = "$SID" ] && idle; }
wait_for 60 same && ok "the started-again session is the same conversation" || fail "another conversation: $(sid), not $SID"
docker restart -t 5 "$c" >/dev/null; docker exec -d -u agent "$c" python3 /opt/fake_model.py 8099
wait_for 90 same && ok "after a container restart the role goes on with the same conversation" || fail "after the restart: $(sid), not $SID: $(docker logs "$c" 2>&1 | tail -4)"
bad=00000000-0000-4000-8000-000000000001
A sh -c "cd /home/agent/.claude/projects/* && printf '{\"type\":\"custom-title\",\"customTitle\":\"alice\",\"sessionId\":\"$bad\"}\\n' > $bad.jsonl"
docker restart -t 5 "$c" >/dev/null; docker exec -d -u agent "$c" python3 /opt/fake_model.py 8099
fresh() { docker logs "$c" 2>&1 | grep -q "conversation $bad did not come up last time" && idle; }
wait_for 90 fresh && ok "a conversation that does not come up is left: a new session starts, no loop" || fail "no fresh session: $(docker logs "$c" 2>&1 | tail -6)"
# 24-bit colour: Claude Code is told of it and tmux passes it to the viewer
A sh -c "tr '\0' '\n' < /proc/\$(claude agents --json | jq -r '.[0].pid')/environ" | grep -qx COLORTERM=truecolor && T show -s terminal-features | grep -q RGB \
  && ok "24-bit colour: COLORTERM in the session, RGB in tmux" || fail "colour: $(T show -s terminal-features)"
# copy reaches the viewer: tmux passes OSC 52 up and the mouse selects in tmux, as on the workstation
[ "$(T show -gv set-clipboard 2>/dev/null)" = on ] && [ "$(T show -gv mouse 2>/dev/null)" = on ] && ok "tmux: set-clipboard on, mouse on (copy reaches the viewer's clipboard)" || fail "tmux clipboard/mouse: $(T show -gv set-clipboard 2>&1) $(T show -gv mouse 2>&1)"

exit "$FAILED"
