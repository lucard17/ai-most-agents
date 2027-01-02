#!/usr/bin/env bash
# The role's tooling: install-tools.sh writes the ssh config and key, the plan env and the git identity from the mounted conf
# and the secret files (and removes what a removed secret leaves); the session gets GITLAB_TOKEN from the secret glab-token;
# mp-clone.sh clones the writable workspace and its nested repositories with a git stand-in (the ssh transport itself is
# exercised on a real host).
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir)
wait_for() { local n=$1; shift; for _ in $(seq 1 "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
owner() { docker run --rm -v "$1:/h" --entrypoint "" "$IMAGE" chown -R 1000:1000 /h; }

# --- 1. the full start: install-tools + the session's GITLAB_TOKEN and PATH ------------------------------------------------
t="$d/tools"; mkdir -p "$t/conf/ssh/config.d" "$t/secrets" "$t/home" "$d/out"
printf 'deepseek-key agent\nssh-key agent optional\nplan-env agent optional\nglab-token agent optional\n' > "$t/conf/secrets.conf"
printf 'localhost\n' > "$t/conf/allowlist.txt"
printf 'Host gitlab.example.com\n  HostName gitlab.example.com\n  User git\n  Port 2222\n' > "$t/conf/ssh/config"
printf 'gitlab.example.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestHostKey\n' > "$t/conf/ssh/known_hosts"
printf 'Host work\n  HostName 192.0.2.10\n' > "$t/conf/ssh/config.d/work.conf"
printf '[user]\n\tname = Alice\n\temail = alice@example.com\n' > "$t/conf/gitconfig"
printf 'k-ds' > "$t/secrets/deepseek-key"
printf 'glab-tok-123' > "$t/secrets/glab-token"
printf -- '-----BEGIN OPENSSH PRIVATE KEY-----\ntest\n-----END OPENSSH PRIVATE KEY-----\n' > "$t/secrets/ssh-key"
printf 'PLAN_URL=https://plan.example/plan\nPLAN_TOKEN=tok-123\nPLAN_AGENT=alice\n' > "$t/secrets/plan-env"
cat > "$d/fake-claude" <<'FAKE'
#!/bin/sh
{ echo "gitlab_token=${GITLAB_TOKEN:-unset}"
  echo "gitlab_host=${GITLAB_HOST:-unset}"
  echo "plan_home=${AI_PLAN_HOME:-unset}"
  echo "path=${PATH:-unset}"
} > /out/tools.env
sleep 3
FAKE
chmod 755 "$d/fake-claude"; owner "$t/home"
c=$(newname tools); CONTAINERS+=("$c")
docker run -d --name "$c" --cap-add NET_ADMIN --cap-add NET_RAW -e AIA_BOT_ROLE=alice -e GITLAB_HOST=https://gitlab.example \
  -v "$t/conf:/etc/aia-bot:ro" -v "$t/secrets:/run/secrets:ro" -v "$t/home:/home/agent" \
  -v "$d/fake-claude:/usr/local/bin/claude:ro" -v "$d/out:/out" "$IMAGE" >/dev/null
wait_for 30 test -s "$d/out/tools.env" || fail "the session did not start: $(docker logs "$c" 2>&1 | tail -6)"
env=$(cat "$d/out/tools.env" 2>/dev/null)
case "$env" in *gitlab_token=glab-tok-123*) ok "the secret glab-token reaches the session as GITLAB_TOKEN" ;; *) fail "glab token: $env" ;; esac
case "$env" in *gitlab_host=https://gitlab.example*) ok "GITLAB_HOST of the container reaches the session" ;; *) fail "gitlab host: $env" ;; esac
case "$env" in *plan_home=/opt/ai-plan*) ok "AI_PLAN_HOME is in the session's environment" ;; *) fail "plan home: $env" ;; esac
case "$env" in *path=*:/home/agent/.local/bin) ok "the agent's ~/.local/bin is on PATH (provider launchers)" ;; *) fail "path: $env" ;; esac
check "~/.ssh is 700; config 600, known_hosts 644, config.d 600" sh -c '[ "$(stat -c %a "$1/.ssh")" = 700 ] && [ "$(stat -c %a "$1/.ssh/config")" = 600 ] && [ "$(stat -c %a "$1/.ssh/known_hosts")" = 644 ] && [ "$(stat -c %a "$1/.ssh/config.d/work.conf")" = 600 ]' _ "$t/home"
check "the ssh config and known_hosts come from conf/ssh" sh -c 'grep -q "Port 2222" "$1/.ssh/config" && grep -q TestHostKey "$1/.ssh/known_hosts" && grep -q 192.0.2.10 "$1/.ssh/config.d/work.conf"' _ "$t/home"
check "the secret ssh-key is ~/.ssh/id_ed25519, mode 600" sh -c '[ "$(stat -c %a "$1/.ssh/id_ed25519")" = 600 ] && grep -q "OPENSSH PRIVATE KEY" "$1/.ssh/id_ed25519"' _ "$t/home"
check "the secret plan-env is ~/.config/aiplan/env, mode 600" sh -c '[ "$(stat -c %a "$1/.config/aiplan/env")" = 600 ] && grep -q "^PLAN_AGENT=alice$" "$1/.config/aiplan/env"' _ "$t/home"
check "the git identity comes from conf/gitconfig" sh -c 'grep -q "email = alice@example.com" "$1/.gitconfig"' _ "$t/home"

# --- 2a. without conf/gitconfig: the role gets its own default identity l17-<role>; a hand-made file keeps it ---------------
dt="$d/def"; mkdir -p "$dt/home"; owner "$dt/home"
no-gitconf() { docker run --rm -e AIA_BOT_ROLE=alice -e GITLAB_HOST=https://gitlab.example.com -v "$dt/home:/home/agent" --entrypoint "" "$IMAGE" \
  /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-tools.sh >/dev/null 2>&1; }
no-gitconf || fail "install-tools failed without conf/gitconfig"
check "without conf/gitconfig ~/.gitconfig gets the role identity l17-<role>, mode 644" sh -c '[ "$(stat -c %a "$1/.gitconfig")" = 644 ] && grep -q "name = l17-alice" "$1/.gitconfig" && grep -q "email = l17-alice@example.com" "$1/.gitconfig"' _ "$dt/home"
printf '[url "https://gitlab.example/"]\n\tinsteadOf = ssh://git@gitlab.example:2222/\n[user]\n\tname = Manual\n' > "$dt/home/.gitconfig"
owner "$dt/home"; no-gitconf || fail "install-tools failed on a hand-made ~/.gitconfig"
check "a hand-made ~/.gitconfig keeps its name and sections; only the missing email is filled" sh -c 'grep -q "name = Manual" "$1/.gitconfig" && grep -q "email = l17-alice@example.com" "$1/.gitconfig" && grep -q "insteadOf" "$1/.gitconfig"' _ "$dt/home"
rm -rf "$dt/home"; mkdir -p "$dt/home"; owner "$dt/home"
docker run --rm -e AIA_BOT_ROLE=alice -v "$dt/home:/home/agent" --entrypoint "" "$IMAGE" \
  /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-tools.sh >/dev/null 2>&1 || fail "install-tools failed without GITLAB_HOST"
check "without GITLAB_HOST the mail falls back to l17-<role>@agents.local" sh -c 'grep -q "email = l17-alice@agents.local" "$1/.gitconfig"' _ "$dt/home"

# --- 2. a removed secret leaves no copy behind (install-tools is run again) ------------------------------------------------
run-tools() { docker run --rm -v "$t/conf:/etc/aia-bot:ro" -v "$t/secrets:/run/secrets:ro" -v "$t/home:/home/agent" --entrypoint "" "$IMAGE" \
  bash -c '/opt/aia-bot/install-secrets.sh && /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/install-tools.sh' >/dev/null 2>&1; }
printf 'deepseek-key agent\n' > "$t/conf/secrets.conf"; rm -f "$t/secrets/ssh-key" "$t/secrets/plan-env" "$t/secrets/glab-token"
run-tools || fail "install-tools failed without the optional secrets"
check "without the secrets: no ssh key, no plan env, the ssh config stays" sh -c '[ ! -e "$1/.ssh/id_ed25519" ] && [ ! -e "$1/.config/aiplan/env" ] && [ -f "$1/.ssh/config" ]' _ "$t/home"

# --- 2b. the workspace ssh map and ~/p/mp ------------------------------------------------------------------------------------
mkdir -p "$t/conf/mp-workspace"; printf 'Host a\n  HostName 192.0.2.1\n  ProxyJump gate\nHost b\n  proxyjump=gate\n  Port 22\n' > "$t/conf/mp-workspace/hosts.conf"
map=/home/agent/.config/mp-workspace/hosts.conf
H() { docker run --rm -v "$t/home:/home/agent" -v "$t/conf:/conf:ro" --entrypoint "" "$IMAGE" sh -c "$1" 2>&1; }   # the home is the agent's (uid 1000): look from inside
run-tools; H "[ \$(stat -c %a $map) = 600 ] && cmp -s $map /conf/mp-workspace/hosts.conf" && ok "conf/mp-workspace/hosts.conf is copied as it is, mode 600" || fail "hosts.conf copy"
touch "$t/conf/mp-workspace/drop-proxyjump"; run-tools
H "! grep -qi proxyjump $map && grep -q 192.0.2.1 $map && grep -q 'Port 22' $map" && ok "drop-proxyjump removes only the ProxyJump lines" || fail "drop-proxyjump: $(H "cat $map")"
rm -r "$t/conf/mp-workspace"; run-tools; H "[ ! -e $map ]" && ok "a removed hosts.conf leaves no copy" || fail "stale hosts.conf"
H '[ "$(readlink /home/agent/p/mp)" = /home/agent/work/mp ]' && ok "~/p/mp points at ~/work/mp" || fail "~/p/mp: $(H 'ls -la /home/agent/p')"
H 'rm /home/agent/p/mp && mkdir /home/agent/p/mp && chown -R 1000:1000 /home/agent/p'; run-tools
H '[ -d /home/agent/p/mp ] && [ ! -L /home/agent/p/mp ]' && ok "an existing ~/p/mp is left alone" || fail "~/p/mp was replaced"

# --- 3. mp-clone.sh: what is missing is cloned; existing checkouts and untracked files are left alone (git stand-in) --------
m="$d/mp"; mkdir -p "$m/bin" "$m/out" "$m/home" "$m/conf"
cat > "$m/bin/git" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> /out/git.log
if [ "${1:-}" = clone ]; then d="${@: -1}"; mkdir -p "$d/.git"; fi
exit 0
STUB
chmod 755 "$m/bin/git"
printf 'MP_GIT_URL=ssh://git@gitlab.example:2222/team/mp-workspace.git\nMP_GIT_BASE=ssh://git@gitlab.example:2222/team\nMP_REPOS=ai-tools\n' > "$m/conf/mp.conf"
printf 'GIT\n' > "$m/conf/pass-env"
owner "$m/home"; chmod 777 "$m/out"
MP() { docker run --rm -v "$m/bin:/stub:ro" -v "$m/out:/out" -v "$m/home:/home/agent" -v "$m/conf:/etc/aia-bot:ro" --entrypoint "" \
  -e GIT=/stub/git "$@" "$IMAGE" /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/mp-clone.sh sync 2>&1; }

out=$(MP -e MP_REPOS="ai-tools extra"); rc=$?
[ "$rc" = 0 ] && ok "mp-clone sync: exit 0" || fail "mp-clone sync ($rc): $out"
log=$(cat "$m/out/git.log" 2>/dev/null)
case "$log" in *"clone -q ssh://git@gitlab.example:2222/team/mp-workspace.git /home/agent/work/mp"*) ok "the workspace is cloned into ~/work/mp from MP_GIT_URL" ;; *) fail "workspace clone: $log" ;; esac
case "$log" in *"clone -q ssh://git@gitlab.example:2222/team/ai-tools.git /home/agent/work/mp/ai-tools"*) ok "a nested repo of MP_REPOS is cloned under the workspace (MP_GIT_BASE)" ;; *) fail "nested clone: $log" ;; esac
case "$log" in *"clone -q ssh://git@gitlab.example:2222/team/extra.git /home/agent/work/mp/extra"*) ok "MP_GIT_BASE from mp.conf works when the environment names another repo" ;; *) fail "nested from conf base: $log" ;; esac
: > "$m/out/git.log"
out=$(MP -e MP_REPOS="ai-tools extra"); rc=$?
[ "$rc" = 0 ] && [ -z "$(grep -v ' rev-parse -q --verify HEAD$' "$m/out/git.log")" ] && ok "a second sync leaves existing checkouts alone (only the HEAD check, no clone/fetch/checkout)" || fail "second sync: rc $rc, git log: $(cat "$m/out/git.log")"
case "$out" in *"already a git checkout"*) ok "a second sync says the checkout is left as it is" ;; *) fail "second sync message: $out" ;; esac
case "$log" in *" clean "*) fail "mp-clone ran git clean (it would delete role files)" ;; *) ok "mp-clone never cleans: role files survive" ;; esac

# a non-empty directory without .git (a home copied in before the clone): history is started, untracked files stay
m2="$d/mp2"; mkdir -p "$m2/conf" "$m2/home/work/mp/temp/alice"; echo ctx > "$m2/home/work/mp/temp/alice/context.md"
printf 'MP_GIT_URL=ssh://git@gitlab.example:2222/team/mp-workspace.git\n' > "$m2/conf/mp.conf"
printf 'GIT\n' > "$m2/conf/pass-env"; owner "$m2/home"; : > "$m/out/git.log"
out=$(docker run --rm -v "$m/bin:/stub:ro" -v "$m/out:/out" -v "$m2/home:/home/agent" -v "$m2/conf:/etc/aia-bot:ro" --entrypoint "" \
  -e GIT=/stub/git "$IMAGE" /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/mp-clone.sh sync 2>&1); rc=$?
log=$(cat "$m/out/git.log")
[ "$rc" = 0 ] && ok "mp-clone sync: a non-empty directory is initialised" || fail "non-empty init ($rc): $out"
case "$log" in *"init -q"*) ok "the non-empty directory gets a git history (init)" ;; *) fail "init: $log" ;; esac
case "$log" in *"fetch -q origin"*"checkout -q -B main origin/main"*) ok "the workspace branch is fetched and checked out" ;; *) fail "fetch/checkout: $log" ;; esac
check "the untracked role home survives the init clone" test -f "$m2/home/work/mp/temp/alice/context.md"

# pull: a clean default branch is fast-forwarded; changed files and another branch are left alone (real git, local remotes)
cat > "$d/pull.sh" <<'PULL'
set -e; export HOME=/tmp/h GIT_CONFIG_GLOBAL=/tmp/gc; mkdir -p $HOME; git config --global user.email a@example.com; git config --global user.name A; git config --global init.defaultBranch main
mk() { git init -q /tmp/src-$1; cd /tmp/src-$1; echo 1 > f; git add f; git commit -qm 1; }
for r in ws clean dirty branch; do mk $r; done
git clone -q /tmp/src-ws /tmp/w; for r in clean dirty branch; do git clone -q /tmp/src-$r /tmp/w/$r; done
echo mine > /tmp/w/dirty/f; git -C /tmp/w/branch checkout -qb work
for r in ws clean dirty branch; do cd /tmp/src-$r; echo 2 > f; git commit -qam 2; done
MP_DIR=/tmp/w MP_GIT_URL=ssh://git@gitlab.example/x.git AIA_BOT_MP_CONF=/none /opt/aia-bot/mp-clone.sh pull 2>/tmp/log; echo "rc=$? ws=$(cat /tmp/w/f) clean=$(cat /tmp/w/clean/f) dirty=$(cat /tmp/w/dirty/f) branch=$(cat /tmp/w/branch/f)"; cat /tmp/log
PULL
out=$(docker run --rm -v "$d/pull.sh:/pull.sh:ro" --entrypoint "" "$IMAGE" bash /pull.sh 2>&1)
case "$out" in *"rc=0 ws=2 clean=2 dirty=mine branch=1"*) ok "mp-clone pull: fast-forwards clean checkouts, leaves changed files and other branches" ;; *) fail "pull: $out" ;; esac

# commas work as well as spaces
: > "$m/out/git.log"
out=$(MP -e MP_REPOS="ai-tools,third, fourth"); rc=$?
[ "$rc" = 0 ] && grep -q '/team/third.git ' "$m/out/git.log" && grep -q '/team/fourth.git ' "$m/out/git.log" && ok "MP_REPOS takes commas and spaces" || fail "commas ($rc): $out"

# refusals
out=$(MP -e MP_REPOS="bad/name"); rc=$?
[ "$rc" != 0 ] && ok "a bad nested repo name is refused" || fail "bad repo name accepted: $out"
out=$(docker run --rm --entrypoint "" "$IMAGE" /opt/aia-bot/run-as.sh agent -- /opt/aia-bot/mp-clone.sh sync 2>&1); rc=$?
[ "$rc" != 0 ] && ok "without MP_GIT_URL (and no mp.conf) the clone is refused" || fail "missing MP_GIT_URL accepted: $out"
exit "$FAILED"
