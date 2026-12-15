#!/usr/bin/env bash
# The alarm of the chat bridge inside the container, with the real Claude Code binary and no model, no chat: the role's session
# runs in tmux on the container's socket (window agents:<role>); `claude agents --json` lists it; an event put into its inbox is
# delivered by the dispatcher (the loopback courier, an inter-session message) into that pane. The model address is a closed
# loopback port, so the session never answers; only the arrival of the wake in the pane is checked.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir); mkdir -p "$d/conf" "$d/secrets" "$d/home"
printf 'localhost\n' > "$d/conf/allowlist.txt"
printf 'deepseek-key agent\nbot-token agent optional\nedge-secret agent optional\n' > "$d/conf/secrets.conf"
printf 'k-ds' > "$d/secrets/deepseek-key"; printf 'bot-tok-111' > "$d/secrets/bot-token"; printf 'edge-sec-222' > "$d/secrets/edge-secret"
sed -e 's/^SESSIONS=.*/SESSIONS=alice/' -e 's/:alice-helper/:alice/g' -e 's#https://chat.example.com#http://chat.invalid#' \
    "$ROOT/deploy/container/connection.env.example" > "$d/conf/connection.env"
# the role's agent definition lives in its home volume (as in the README); the home is owned by the agent
mkdir -p "$d/home/.claude/agents"
printf -- '---\nname: alice\ndescription: test role\n---\nYou are a test role.\n' > "$d/home/.claude/agents/alice.md"
docker run --rm -v "$d/home:/h" --entrypoint "" "$IMAGE" chown -R 1000:1000 /h
c=$(newname wake); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice -e AIA_BOT_CONNECTION=main -e DEEPSEEK_BASE_URL=http://127.0.0.1:9 \
  -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -v "$d/home:/home/agent" "$IMAGE" >/dev/null
A() { docker exec "$c" /opt/aia-bot/run-as.sh agent -- "$@"; }
up=0; for _ in $(seq 1 60); do
  [ "$(A sh -c 'claude agents --json 2>/dev/null | jq -r ".[0].name + \" \" + .[0].status"' 2>/dev/null)" = "alice idle" ] && { up=1; break; }; sleep 1
done
[ "$up" = 1 ] && ok "claude agents --json lists the session of the role (name alice, idle) from inside the container" || { fail "the session is not listed: $(docker logs "$c" 2>&1 | tail -5)"; exit 1; }
check "the session is the window agents:alice on the container's tmux socket" docker exec -u agent "$c" sh -c 'tmux -S /var/lib/aia/tmux.sock list-windows -t agents -F "#{window_name}" | grep -qx alice'
tm() { docker exec -u agent "$c" tmux -S /var/lib/aia/tmux.sock "$@"; }
pane() { tm capture-pane -p -t agents:alice; }
tm send-keys -t agents:alice '/ai-most:inb'; sleep 2
pane | grep -q 'ai-most:inbox' && ok "the bridge's commands are loaded in the session (/ai-most:inbox)" || fail "no /ai-most:inbox in the session: $(pane | tail -4)"
tm send-keys -t agents:alice C-u
A aimost inbox put alice "ping from a test" --from bob --role owner --kind message >/dev/null
got=0; for _ in $(seq 1 40); do pane | grep -q 'new in inbox' && { got=1; break; }; sleep 1; done
[ "$got" = 1 ] && ok "an event in the inbox wakes the idle session in tmux (the dispatcher's inter-session message lands in the pane)" || fail "no wake in the pane: $(pane | tail -6; A tail -5 /var/lib/aimost/inbox/dispatch.log)"
# an event forwarded from another machine: the far side of `aimost inbox put-json` inside the container, as the sender's ssh would run it
printf '{"from":"mate","kind":"message","text":"forwarded hello","id":"fwdtest0001"}' | docker exec -i "$c" /opt/aia-bot/run-as.sh agent -- aimost inbox put-json alice
[ "$(A aimost inbox count alice)" -ge 1 ] && A sh -c 'grep -q "forwarded hello" /var/lib/aimost/inbox/alice.jsonl' && ok "put-json takes a forwarded event into the container's inbox" || fail "put-json did not store the event"
printf '{"from":"mate","kind":"message","text":"forwarded hello","id":"fwdtest0001"}' | docker exec -i "$c" /opt/aia-bot/run-as.sh agent -- aimost inbox put-json alice
[ "$(A grep -c 'forwarded hello' /var/lib/aimost/inbox/alice.jsonl)" = 1 ] && ok "a repeated forward of the same id is not stored twice" || fail "a forwarded event was stored twice"
case "$(A tail -3 /var/lib/aimost/inbox/dispatch.log)" in *"wake alice"*) ok "the dispatch log records the wake" ;; *) fail "no wake line in the dispatch log" ;; esac
exit "$FAILED"
