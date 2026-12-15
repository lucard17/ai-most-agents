#!/usr/bin/env bash
# The supervisor restarts a dummy service with a backoff, runs it as its user, skips a service whose secret is absent;
# the agent service keeps the token out of the tmux server and gives it to the claude command (a fake claude).
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir); mkdir "$d/conf" "$d/secrets"
cat > "$d/conf/services.conf" <<'CONF'
# name user command
dummy   agent   echo "run uid=$(id -u)" >> /tmp/dummy.log; sleep 1
gated?nosuch   agent   echo should-not-run >> /tmp/gated.log
CONF
out=$(drun -v "$d/conf:/etc/aia-bot:ro" -e AIA_BOT_BACKOFF_MAX=1 -- sh -c '(timeout 9 /opt/aia-bot/supervise.sh >/dev/null 2>&1; true); cat /tmp/dummy.log; ls /tmp/gated.log 2>&1' 2>&1)
n=$(printf '%s\n' "$out" | grep -c 'run uid=1000')
[ "$n" -ge 3 ] && ok "the dummy service ran $n times as uid 1000 (restarted)" || fail "dummy service restarts: $out"
case "$out" in *"No such file"*) ok "a service whose secret is absent does not start" ;; *) fail "gated service ran: $out" ;; esac

# the agent service with a fake claude: token only in the claude process, bypass flag by mode
printf 'deepseek-key agent\n' > "$d/conf/secrets.conf"; printf 'tok-xyz' > "$d/secrets/deepseek-key"
cat > "$d/claude-fake" <<'FAKE'
#!/bin/sh
{ echo "args=$*"; echo "cwd=$(pwd)"; echo "token=$ANTHROPIC_AUTH_TOKEN"; echo "leak=${CONTAINER_LEAK:-none}"; } > /tmp/claude.out
sleep 5
FAKE
chmod 755 "$d/claude-fake"
sess='/opt/aia-bot/install-secrets.sh && /opt/aia-bot/install-settings.sh && chown agent /var/lib/aia && su agent -s /bin/sh -c "true" && (/opt/aia-bot/run-as.sh agent -- /opt/aia-bot/agent-session.sh >/tmp/sess.log 2>&1 &) ; sleep 6'
probe='cat /tmp/claude.out; echo "trust=$(jq -r ".projects[\"/home/agent/work\"].hasTrustDialogAccepted" /home/agent/.claude.json)"; echo ---; tmuxpid=$(pgrep -f "tmux.*new-session" | head -1); [ -z "$tmuxpid" ] && tmuxpid=$(pgrep -x tmux | head -1); echo "tmuxpid=$tmuxpid tmuxtoken=$(tr "\0" "\n" < /proc/$tmuxpid/environ | grep -c tok-xyz)"; tmux -S /var/lib/aia/tmux.sock list-windows -t agents -F "win=#{window_name}"; ls -l /var/lib/aia/tmux.sock | cut -c1-10'
for mode in bypass dontAsk; do
  out=$(drun -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro" -v "$d/claude-fake:/usr/local/bin/claude:ro" -e CONTAINER_LEAK=zzz -e AIA_BOT_ROLE=alice -e AIA_BOT_PERMISSIONS=$mode -- bash -c "$sess; $probe" 2>&1)
  case "$out" in *token=tok-xyz*) ok "[$mode] the claude command got the token" ;; *) fail "[$mode] no token in claude: $out" ;; esac
  case "$out" in *leak=none*) ok "[$mode] the container environment did not reach claude" ;; *) fail "[$mode] leak: $out" ;; esac
  case "$out" in *"tmuxpid="[0-9]*" tmuxtoken=0"*) ok "[$mode] the tmux server environment has no token" ;; *) fail "[$mode] tmux environ: $out" ;; esac
  case "$out" in *"cwd=/home/agent/work"*) ok "[$mode] claude starts in the session directory, not the home" ;; *) fail "[$mode] cwd: $out" ;; esac
  case "$out" in *"trust=true"*) ok "[$mode] the start directory is pre-trusted (no trust dialog)" ;; *) fail "[$mode] trust: $out" ;; esac
  case "$out" in *"win=alice"*) ok "[$mode] one window named after the role on the socket" ;; *) fail "[$mode] window: $out" ;; esac
  if [ "$mode" = bypass ]; then
    case "$out" in *"args="*"--dangerously-skip-permissions"*"--agent alice -n alice"*) ok "[bypass] claude started with --dangerously-skip-permissions --agent alice -n alice" ;; *) fail "[bypass] args: $out" ;; esac
  else
    case "$out" in *dangerously*) fail "[dontAsk] bypass flag was added" ;; *"--agent alice"*) ok "[dontAsk] no bypass flag" ;; *) fail "[dontAsk] args: $out" ;; esac
  fi
done
exit "$FAILED"
