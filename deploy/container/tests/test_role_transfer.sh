#!/usr/bin/env bash
# role-transfer.sh on the host (no docker): export a role's state from a workstation layout into a tar.gz, import it into a
# container host layout (home volume, state volume, conf/provider.conf, env file); the provider settings derived from the
# recipe and the workstation config; the remote forwarding config.
. "$(dirname "$0")/lib.sh"
RT="$ROOT/deploy/container/role-transfer.sh"
esc() { printf '%s' "$1" | sed 's/[^A-Za-z0-9-]/-/g'; }
d=$(tmpdir)
ws="$d/ws"; home="$ws/temp/alice"; claude="$d/claude"; state="$d/state"; ai="$d/ai"; agents="$d/agents"
mkdir -p "$home" "$claude/agent-memory/alice" "$state/inbox" "$state/reminders" "$state/asks" "$state/marks" "$state/link" \
  "$ai/recipes" "$ai/pins" "$agents" "$d/roles"
proj=$(esc "$ws")
mkdir -p "$claude/projects/$proj/memory"
printf '# alice home\n' > "$home/context.md"; printf 'note\n' > "$home/notes.md"
printf '# agent memory\n' > "$claude/agent-memory/alice/MEMORY.md"
printf '# project memory\n' > "$claude/projects/$proj/memory/MEMORY.md"
printf -- '---\nname: alice\n---\nYou are alice.\n' > "$d/roles/alice.md"; ln -s "$d/roles/alice.md" "$agents/alice.md"
printf '{"at":"2026-12-25T10:00:00+03:00","from":"l17","kind":"message","text":"hi"}\n' > "$state/inbox/alice.jsonl"
printf '1798000000000\n' > "$state/inbox/alice.cursor"; printf 'chat\n' > "$state/inbox/alice.mode"; : > "$state/inbox/alice.lock"
printf '[{"id":"r1"}]\n' > "$state/reminders/alice.json"; printf '{"q":1}\n' > "$state/asks/alice.jsonl"; printf 'mark\n' > "$state/marks/alice"
printf '{"since":1}\n' > "$state/link/main.alice.json"; printf '{"login":"l17"}\n' > "$state/link/main.owner.json"
printf '{"posts":[]}\n' > "$state/link/main.commands.json"; printf '{"since":1}\n' > "$state/link/other.alice.json"
sid=11111111-2222-3333-4444-555555555555
cat > "$ai/recipes/alice.json" <<EOF
{"name":"alice","session_id":"$sid","cwd":"$ws","launcher":"claude-claude-ams2","claude_dir":"$d/claude-ams2","settings":{"model":"opus[1m]","window":1000000,"tiers":[40,50,60]}}
EOF
printf '%s\n' "$home" > "$ai/pins/$sid"
cat > "$d/config.json" <<'EOF'
{"claude-ams2": {"preset": "claude", "oauth": true},
 "go": {"base_url": "https://go.example/anthropic", "model": "go-model", "window": 500000},
 "go-c": {"preset": "go"}}
EOF
mkdir -p "$d/config/aimost"; printf 'main\n' > "$d/config/aimost/default"

# --- export: resources are found via the recipe pin; the tar holds the pieces; the provider is derived ---------------
out=$(XDG_CONFIG_HOME="$d/config" bash "$RT" export alice --out "$d/alice.tgz" --claude-dir "$claude" --agents-dir "$agents" --state-dir "$state" --ai-dir "$ai" --config "$d/config.json" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "export alice: exit 0" || fail "export alice ($rc): $out"
list=$(tar -tzf "$d/alice.tgz" 2>/dev/null)
check "the archive has the home, followed agent file, memories, ai-most state and metadata" sh -c '
  tar -tzf "$1" | grep -qx "./home/context.md" && tar -tzf "$1" | grep -qx "./home/notes.md" &&
  tar -tzf "$1" | grep -qx "./agents/alice.md" && tar -tzf "$1" | grep -qx "./memory/agent-memory/MEMORY.md" &&
  tar -tzf "$1" | grep -qx "./memory/project/MEMORY.md" && tar -tzf "$1" | grep -qx "./aimost/inbox/alice.jsonl" &&
  tar -tzf "$1" | grep -qx "./meta/provider.json"' _ "$d/alice.tgz"
check "the agent file is a plain file (the symlink is followed), not a link" sh -c '[ "$(tar -tvzf "$1" ./agents/alice.md | cut -c1)" != l ]' _ "$d/alice.tgz"
check "a lock file and another connection of the state are not taken" sh -c '! tar -tzf "$1" | grep -q "alice.lock" && ! tar -tzf "$1" | grep -q "other.alice" && tar -tzf "$1" | grep -q "./aimost/link/main.owner.json"' _ "$d/alice.tgz"
mkdir -p "$d/x"; tar -xzf "$d/alice.tgz" -C "$d/x"
check "meta/provider.json: the OAuth provider keeps its name, model and window from the recipe settings" sh -c 'jq -e ".provider == \"claude-ams2\" and .launcher == \"claude-claude-ams2\" and .model == \"opus[1m]\" and .window == 1000000 and .tiers == \"40 50 60\"" "$1/meta/provider.json"' _ "$d/x"
check "meta/role.json: the home is temp/alice, the connection main" sh -c 'jq -e ".role == \"alice\" and .home_rel == \"temp/alice\" and .connection == \"main\"" "$1/meta/role.json"' _ "$d/x"

# --- import: the container host layout -----------------------------------------------------------------------------
mkdir -p "$d/vm-etc/alice/conf"
printf 'PROXY=http://10.0.0.1:3128\nTZ=Europe/Amsterdam\nMODEL=old-model\n' > "$d/vm-etc/alice/conf/provider.conf"
out=$(bash "$RT" import alice --in "$d/alice.tgz" --home-root "$d/vm-home" --etc-root "$d/vm-etc" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "import alice: exit 0" || fail "import alice ($rc): $out"
hv="$d/vm-home/alice/home"; sv="$d/vm-home/alice/state"
check "the work home is under work/mp/temp/alice of the home volume" sh -c '[ "$(cat "$1/work/mp/temp/alice/context.md")" = "# alice home" ] && [ -f "$1/work/mp/temp/alice/notes.md" ]' _ "$hv"
check "the role definition is in ~/.claude/agents" sh -c 'grep -q "You are alice" "$1/.claude/agents/alice.md"' _ "$hv"
check "the agent memory is ~/.claude/agent-memory/alice" sh -c 'grep -q "agent memory" "$1/.claude/agent-memory/alice/MEMORY.md"' _ "$hv"
check "the project memory is under the escaped container work dir, for the plain and the provider claude-ams2 config dir" sh -c 'grep -q "project memory" "$1/.claude/projects/-home-agent-work-mp/memory/MEMORY.md" && grep -q "project memory" "$1/.config/providers/claude-ams2/claude/projects/-home-agent-work-mp/memory/MEMORY.md"' _ "$hv"
check "the ai-most state is in the state volume (inbox, reminders, asks, marks, link)" sh -c '[ -s "$1/inbox/alice.jsonl" ] && [ -f "$1/reminders/alice.json" ] && [ -f "$1/asks/alice.jsonl" ] && [ -f "$1/marks/alice" ] && [ -f "$1/link/main.alice.json" ] && [ ! -e "$1/inbox/alice.lock" ]' _ "$sv"
check "provider.conf: PROVIDER/MODEL/WINDOW from the role, PROXY/TZ of the host kept" sh -c 'grep -qx "PROVIDER=claude-ams2" "$1/provider.conf" && grep -qx "MODEL=opus\[1m\]" "$1/provider.conf" && grep -qx "WINDOW=1000000" "$1/provider.conf" && grep -qx "PROXY=http://10.0.0.1:3128" "$1/provider.conf" && grep -qx "TZ=Europe/Amsterdam" "$1/provider.conf" && ! grep -q "^MODEL=old-model" "$1/provider.conf"' _ "$d/vm-etc/alice/conf"
check "the env file: workdir, home pin, mp sync, context tiers" sh -c 'grep -qx "AIA_BOT_WORKDIR=/home/agent/work/mp" "$1/env" && grep -qx "AIA_HOME_PIN=/home/agent/work/mp/temp/alice" "$1/env" && grep -qx "AIA_BOT_MP_SYNC=1" "$1/env" && grep -qx "AIA_CONTEXT_TIERS=40 50 60" "$1/env"' _ "$d/vm-etc/alice"
before=$(cat "$d/vm-etc/alice/env")
out=$(bash "$RT" import alice --in "$d/alice.tgz" --home-root "$d/vm-home" --etc-root "$d/vm-etc" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "a second import: exit 0" || fail "second import ($rc): $out"
[ "$(grep -c '^AIA_BOT_WORKDIR=' "$d/vm-etc/alice/env")" = 1 ] && ok "a second import does not duplicate the env keys" || fail "env after second import: $(cat "$d/vm-etc/alice/env")"

# --- import --keep-config: a prepared host config is not overwritten; a missing one is still written ----------------
printf 'PROVIDER=mine\nMODEL=my-model\n' > "$d/vm-etc/alice/conf/provider.conf"; printf 'AIA_HOME_PIN=/home/agent/work/mp/temp/other\n' > "$d/vm-etc/alice/env"
out=$(bash "$RT" import alice --in "$d/alice.tgz" --keep-config --home-root "$d/vm-home" --etc-root "$d/vm-etc" 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(cat "$d/vm-etc/alice/conf/provider.conf")" = "$(printf 'PROVIDER=mine\nMODEL=my-model')" ] && [ "$(cat "$d/vm-etc/alice/env")" = "AIA_HOME_PIN=/home/agent/work/mp/temp/other" ] && ok "import --keep-config leaves provider.conf and env as they are" || fail "keep-config ($rc): $out"
out=$(bash "$RT" import alice --in "$d/alice.tgz" --keep-config --home-root "$d/k-home" --etc-root "$d/k-etc" 2>&1); rc=$?
[ "$rc" = 0 ] && grep -qx "PROVIDER=claude-ams2" "$d/k-etc/alice/conf/provider.conf" && grep -q "^AIA_HOME_PIN=" "$d/k-etc/alice/env" && ok "import --keep-config writes them when they are missing" || fail "keep-config, nothing there ($rc): $out"

# --- aia-bot like: the config of a new role from an existing one ----------------------------------------------------
L="$d/like"; mkdir -p "$L/old/conf/bin" "$L/old/conf/aimost/remote" "$L/old/secrets" "$L/new/conf" "$L/new/secrets"
printf 'URL=https://chat.example.com\nSESSIONS=old\n' > "$L/old/conf/connection.env"; echo x > "$L/old/conf/bin/job"
echo '{}' > "$L/old/conf/aimost/remote/new.json"; echo '{}' > "$L/old/conf/aimost/remote/peer.json"
echo compose > "$L/old/compose.yaml"; printf 'A=1\nAIA_HOME_PIN=/home/agent/work/mp/temp/old\n' > "$L/old/env"; echo topsecret > "$L/old/secrets/bot-token"
like() { AIA_BOT_ETC="$L" bash "$ROOT/deploy/container/bin/aia-bot" like "$@" 2>&1; }
out=$(like new old); rc=$?
[ "$rc" = 0 ] && grep -qx SESSIONS=new "$L/new/conf/connection.env" && grep -qx AIA_HOME_PIN=/home/agent/work/mp/temp/new "$L/new/env" && grep -qx A=1 "$L/new/env" && [ -f "$L/new/compose.yaml" ] && ok "aia-bot like: conf, compose and env from the other role, its own SESSIONS and home pin" || fail "like ($rc): $out"
[ ! -e "$L/new/conf/bin" ] && [ ! -e "$L/new/conf/aimost/remote/new.json" ] && [ -e "$L/new/conf/aimost/remote/peer.json" ] && ok "aia-bot like: the other role's scripts and a forward to itself are left out" || fail "like leftovers: $(find "$L/new")"
[ -z "$(ls -A "$L/new/secrets")" ] && case "$out" in *topsecret*) false ;; *bot-token*) true ;; *) false ;; esac && ok "aia-bot like: secrets are named, never copied or printed" || fail "like secrets: $out"
out=$(like none old); [ $? != 0 ] && ok "aia-bot like: refused before install-host.sh" || fail "like without a layout: $out"

# --- another provider: a key provider (go-c) from the workstation config object ------------------------------------
home2="$ws/temp/bob"; mkdir -p "$home2"; echo bob > "$home2/context.md"
cat > "$ai/recipes/bob.json" <<EOF
{"name":"bob","session_id":"bbbbbbbb-2222-3333-4444-555555555555","cwd":"$ws","launcher":"claude-go-c"}
EOF
out=$(XDG_CONFIG_HOME="$d/config" bash "$RT" export bob --out "$d/bob.tgz" --claude-dir "$claude" --agents-dir "$agents" --state-dir "$state" --ai-dir "$ai" --config "$d/config.json" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "export bob (key provider): exit 0" || fail "export bob ($rc): $out"
tar -xzf "$d/bob.tgz" -C "$d/x" 2>/dev/null; mkdir -p "$d/xb"; tar -xzf "$d/bob.tgz" -C "$d/xb"
check "meta/provider.json: the go family object gives base_url, model and window; the provider is go-c" sh -c 'jq -e ".provider == \"go-c\" and .base_url == \"https://go.example/anthropic\" and .model == \"go-model\" and .window == 500000" "$1/meta/provider.json"' _ "$d/xb"
out=$(bash "$RT" import bob --in "$d/bob.tgz" --home-root "$d/vm-home" --etc-root "$d/vm-etc" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "import bob: exit 0" || fail "import bob ($rc): $out"
check "bob's provider.conf: PROVIDER=go-c, BASE_URL, MODEL, WINDOW" sh -c 'grep -qx "PROVIDER=go-c" "$1/provider.conf" && grep -qx "BASE_URL=https://go.example/anthropic" "$1/provider.conf" && grep -qx "MODEL=go-model" "$1/provider.conf" && grep -qx "WINDOW=500000" "$1/provider.conf"' _ "$d/vm-etc/bob/conf"
out=$(bash "$RT" import alice --in "$d/bob.tgz" --home-root "$d/vm-home" --etc-root "$d/vm-etc" 2>&1); rc=$?
[ "$rc" != 0 ] && ok "importing another role's archive under this name is refused" || fail "wrong archive accepted: $out"

# --- remote forwarding configs (docs/forwarding.md of ai-most) -----------------------------------------------------
out=$(bash "$RT" remote alice --host vm-agents --container aia-bot-alice --out "$d/remote/alice.json" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "remote alice (container on a host): exit 0" || fail "remote alice ($rc): $out"
check "the remote config sends through ssh + docker exec run-as agent aimost inbox put-json" sh -c 'jq -e ".cmd == [\"ssh\",\"-o\",\"BatchMode=yes\",\"vm-agents\",\"docker\",\"exec\",\"-i\",\"aia-bot-alice\",\"/opt/aia-bot/run-as.sh\",\"agent\",\"--\",\"aimost\",\"inbox\",\"put-json\",\"alice\"] and .timeout_s == 25 and .attempts == 2" "$1"' _ "$d/remote/alice.json"
out=$(bash "$RT" remote bob --host pc-alias --out "$d/remote/bob.json" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "remote bob (role on the host directly): exit 0" || fail "remote bob ($rc): $out"
check "without --container the remote config calls aimost inbox put-json on the host" sh -c 'jq -e ".cmd == [\"ssh\",\"-o\",\"BatchMode=yes\",\"pc-alias\",\"aimost\",\"inbox\",\"put-json\",\"bob\"]" "$1"' _ "$d/remote/bob.json"
out=$(bash "$RT" remote bob --host vm-agents --gate --shared --etc-root "$d/s-etc" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "remote --shared: exit 0" || fail "remote --shared ($rc): $out"
check "remote --shared writes the host address book _shared/remote/<role>.json" sh -c 'jq -e ".cmd == [\"ssh\",\"-o\",\"BatchMode=yes\",\"vm-agents\",\"put-json\",\"bob\"] and .timeout_s == 25 and .attempts == 2" "$1/_shared/remote/bob.json"' _ "$d/s-etc"
out=$(bash "$RT" remote bob --host vm-agents --gate --shared --out "$d/x.json" --etc-root "$d/s-etc" 2>&1); rc=$?
[ "$rc" != 0 ] && ok "remote --shared with --out is refused" || fail "remote --shared --out accepted: $out"

# --- merge: the state of the role from the other machine joins the state here --------------------------------------
M="$d/merge"; mkdir -p "$M/pc/inbox" "$M/pc/reminders" "$M/pc/asks" "$M/vm/inbox" "$M/vm/reminders" "$M/vm/asks"
printf '%s\n' '{"at":"t1","from":"x","kind":"message","text":"one"}' '{"at":"t2","from":"x","kind":"message","text":"two","id":"a1"}' > "$M/pc/inbox/alice.jsonl"
printf '2\n' > "$M/pc/inbox/alice.cursor"; printf 'a1\n' > "$M/pc/inbox/alice.ids"
printf '{"items":[{"id":"r1","text":"here"}],"fired":[{"key":"k0","id":"r0"}]}\n' > "$M/pc/reminders/alice.json"
printf '%s\n' '{"q":"q1","state":"open"}' > "$M/pc/asks/alice.jsonl"
printf '%s\n' '{"at":"t1","from":"x","kind":"message","text":"one"}' '{"at":"t3","from":"y","kind":"message","text":"three"}' '{"at":"t2","from":"x","kind":"message","text":"two (other copy)","id":"a1"}' '{"at":"t4","from":"y","kind":"message","text":"four","id":"b2"}' > "$M/vm/inbox/alice.jsonl"
printf 'b2\na1\nc3\n' > "$M/vm/inbox/alice.ids"
printf '{"items":[{"id":"r1","text":"far"},{"id":"r2","text":"new"}],"fired":[{"key":"k0","id":"r0"},{"key":"k1","id":"r9"}]}\n' > "$M/vm/reminders/alice.json"
printf '%s\n' '{"q":"q1","state":"open"}' '{"q":"q2","state":"open"}' > "$M/vm/asks/alice.jsonl"
out=$(bash "$RT" merge alice --from "$M/vm" --into "$M/pc" 2>&1); rc=$?
[ "$rc" = 0 ] && ok "merge alice: exit 0" || fail "merge alice ($rc): $out"
check "inbox: the missing events are appended, duplicates by line and by id stay out" sh -c '[ "$(wc -l < "$1/pc/inbox/alice.jsonl")" = 4 ] && grep -q "\"three\"" "$1/pc/inbox/alice.jsonl" && grep -q "\"four\"" "$1/pc/inbox/alice.jsonl" && [ "$(grep -c "\"one\"" "$1/pc/inbox/alice.jsonl")" = 1 ] && ! grep -q "other copy" "$1/pc/inbox/alice.jsonl"' _ "$M"
check "inbox: the cursor here stays (the appended lines are unread), the ids of both sides are taken" sh -c '[ "$(cat "$1/pc/inbox/alice.cursor")" = 2 ] && grep -qx a1 "$1/pc/inbox/alice.ids" && grep -qx b2 "$1/pc/inbox/alice.ids" && grep -qx c3 "$1/pc/inbox/alice.ids"' _ "$M"
check "reminders: items by id and fired by key join, the entry here wins on a match" sh -c 'jq -e ".items | map(.id) == [\"r1\",\"r2\"] and (map(select(.id==\"r1\"))[0].text == \"here\")" "$1/pc/reminders/alice.json" && jq -e ".fired | map(.key) == [\"k0\",\"k1\"]" "$1/pc/reminders/alice.json"' _ "$M"
check "asks: the missing lines join, a repeated line stays out" sh -c '[ "$(wc -l < "$1/pc/asks/alice.jsonl")" = 2 ] && grep -q "\"q2\"" "$1/pc/asks/alice.jsonl"' _ "$M"
out=$(bash "$RT" merge alice --from "$M/vm" --into "$M/pc" 2>&1); rc=$?
[ "$rc" = 0 ] && [ "$(wc -l < "$M/pc/inbox/alice.jsonl")" = 4 ] && [ "$(wc -l < "$M/pc/asks/alice.jsonl")" = 2 ] && ok "a second merge changes nothing" || fail "second merge ($rc): $out"
exit "$FAILED"
