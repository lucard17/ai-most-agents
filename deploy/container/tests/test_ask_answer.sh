#!/usr/bin/env bash
# An answer given in chat closes the question dialog of the terminal session: the real Claude Code binary with a stand-in model that
# asks (fixtures/fake_model.py, markers ASK-*), the plugin's PreToolUse hook and watcher from the image, and a stand-in `aimost` that
# reports the answer (fixtures/aimost_stub.py). Checked by the tool result in the transcript.
#   1. single choice, free text, multi-select (with and without free text), several questions, a long wrapped question
#   2. answered in the terminal first: the watcher ends and types nothing
#   3. a session without the watcher: `aia ask once --dry-run` presses nothing, `aia ask once` closes the dialog
#   4. the real bridge: its own record of the dialog, answered with `aimost ask answer --where panel`
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir); mkdir -p "$d/conf" "$d/secrets" "$d/home/.claude/agents"
printf 'localhost\n' > "$d/conf/allowlist.txt"; printf 'deepseek-key agent\n' > "$d/conf/secrets.conf"; printf 'k-ds' > "$d/secrets/deepseek-key"
printf -- '---\nname: alice\ndescription: test role\n---\nYou are a test role.\n' > "$d/home/.claude/agents/alice.md"
docker run --rm -v "$d/home:/h" --entrypoint "" "$IMAGE" chown -R 1000:1000 /h
c=$(newname ask); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice -e DEEPSEEK_BASE_URL=http://127.0.0.1:8099 \
  -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -v "$d/home:/home/agent" -v "$HERE/fixtures/fake_model.py:/opt/fake_model.py:ro" \
  -v "$HERE/fixtures/aimost_stub.py:/usr/local/bin/aimost:ro" "$IMAGE" >/dev/null
A() { docker exec -u agent "$c" "$@"; }
T() { A tmux -S /var/lib/aia/tmux.sock "$@"; }
pane() { T capture-pane -p -t agents:alice 2>/dev/null; }
docker exec -d -u agent "$c" python3 /opt/fake_model.py 8099
status() { A sh -c 'claude agents --json 2>/dev/null | jq -r ".[0].status // empty"'; }
wait_for() { local n=$1; shift; for _ in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
idle() { [ "$(status)" = idle ]; }
wait_for 60 idle || { fail "the session did not come up: $(docker logs "$c" 2>&1 | tail -5)"; exit 1; }
# the answers of the dialogs in the transcript, one JSON object per line, sorted keys
answers() { A sh -c 'cat /home/agent/.claude/projects/*/*.jsonl 2>/dev/null | jq -cS "select(.toolUseResult.answers? != null) | .toolUseResult.answers"'; }
count() { answers | wc -l; }
more_than() { [ "$(count)" -gt "$1" ]; }
log() { A sh -c 'cat /home/agent/.local/state/ai-most-agents/ask-answer.log ${XDG_RUNTIME_DIR:+$XDG_RUNTIME_DIR/ai-most-agents/ask-answer.log} 2>/dev/null'; }
# ask <name> <marker> <answer of the record> <the answers expected in the transcript>
ask() {
  local n; n=$(count)
  printf '%s' "$3" | docker exec -i -u agent "$c" sh -c 'cat > /tmp/answer.json'
  T send-keys -t agents:alice "$2" Enter
  wait_for 60 more_than "$n" || { fail "$1: the dialog stayed open: $(pane | tail -12; log | tail -3)"; T send-keys -t agents:alice Escape; return; }
  local got want; got=$(answers | tail -1); want=$(printf '%s' "$4" | jq -cS .)
  [ "$got" = "$want" ] && ok "$1: the dialog closed with the chosen answer" || fail "$1: $got, not $want"
  wait_for 30 idle
}
Q1="Which color should the button be?"; Q2="Which size should it have?"; QM="Which checks should run before the release?"
LONG_Q="Как выкатывать новую версию сервиса на боевые хосты, если ночью идёт большая загрузка данных, а половина машин уже обновлена на прошлой неделе и откатывать их нежелательно, потому что миграции базы данных там уже применены и обратного пути без простоя нет?"
ask "single choice" ASK-ONE '{"1":"Green"}' "{\"$Q1\":\"Green\"}"
ask "free text" ASK-ONE '{"1":"a colour of my own\nsecond line"}' "{\"$Q1\":\"a colour of my own second line\"}"
ask "multi-select" ASK-MULTI '{"1":"Unit tests, End to end"}' "{\"$QM\":\"Unit tests, End to end\"}"
ask "multi-select free text" ASK-MULTI '{"1":"only the docs"}' "{\"$QM\":\"only the docs\"}"
ask "two questions" ASK-TWO '{"1":"Blue","2":"Large"}' "{\"$Q1\":\"Blue\",\"$Q2\":\"Large\"}"
ask "multi-select and a free text in a set" ASK-MIX '{"1":"Linter, End to end","2":"own text"}' "{\"$QM\":\"Linter, End to end\",\"$Q1\":\"own text\"}"
ask "long wrapped question" ASK-LONG '{"1":"Катить по одному хосту прямо сейчас"}' "{\"$LONG_Q\":\"Катить по одному хосту прямо сейчас\"}"
log | grep -q 'Green\|colour\|docs' && fail "the log holds the text of an answer" || ok "the log holds no answer text"

# 2. the person answers in the terminal first
A rm -f /tmp/answer.json
n=$(count); T send-keys -t agents:alice ASK-ONE Enter
open() { pane | grep -q 'esc to cancel'; }
wait_for 30 open || fail "no dialog"
watching() { A pgrep -f 'aia ask watch'; }
wait_for 10 watching && ok "the hook started a watcher" || fail "no watcher"
T send-keys -t agents:alice 3
wait_for 30 more_than "$n"
gone() { ! watching; }
wait_for 20 gone && ok "answered in the terminal: the watcher ended" || fail "the watcher is still there"
[ "$(answers | tail -1)" = "{\"$Q1\":\"Blue\"}" ] && ok "the terminal answer stands" || fail "answers: $(answers | tail -1)"
wait_for 30 idle

# 3. a session that runs without the hook (switched off here): the pass of `aia ask once`
A sh -c 'mkdir -p /home/agent/.config/ai-most-agents; echo "{\"ask_answer\":{\"enabled\":false}}" > /home/agent/.config/ai-most-agents/config.json'
printf '{"1":"Green"}' | docker exec -i -u agent "$c" sh -c 'cat > /tmp/answer.json'
n=$(count); T send-keys -t agents:alice ASK-ONE Enter
wait_for 30 open || fail "no dialog"
sleep 5
open && ! watching >/dev/null && ok "no hook: the dialog stays open" || fail "no hook: a watcher or no dialog"
out=$(A aia ask once --dry-run 2>&1)
case "$out" in *"would type"*) open && ok "aia ask once --dry-run: would type, nothing pressed" || fail "dry run pressed a key" ;; *) fail "dry run: $out" ;; esac
out=$(A aia ask once 2>&1)
wait_for 30 more_than "$n" && [ "$(answers | tail -1)" = "{\"$Q1\":\"Green\"}" ] && ok "aia ask once closes the open dialog" || fail "once: $out $(pane | tail -10)"
A rm -f /home/agent/.config/ai-most-agents/config.json /tmp/answer.json
wait_for 30 idle

# 4. the real bridge records the dialog itself; the answer comes through its own command
A sh -c 'touch /tmp/real-aimost; mkdir -p /var/lib/aimost/inbox'
n=$(count); T send-keys -t agents:alice ASK-ONE Enter
q() { A sh -c 'aimost ask ls --open --json | jq -r ".questions[-1].q // empty"'; }
asked() { [ -n "$(q)" ]; }
if wait_for 30 asked; then
  A aimost ask answer "$(q)" --option 2 --where panel >/dev/null 2>&1
  wait_for 60 more_than "$n" && [ "$(answers | tail -1)" = "{\"$Q1\":\"Green\"}" ] && ok "the real bridge's record: a panel answer closes the dialog" || fail "panel answer: $(pane | tail -10; log | tail -3)"
else
  fail "the bridge did not record the dialog"
fi
exit "$FAILED"
