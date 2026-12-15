#!/usr/bin/env bash
# The workspace layer: a tree baked by workspace/Dockerfile.example is root-owned and read-only; a tree synced from git at
# start (a fake https git server with a token and its own CA) gets the same, the git host reaches the firewall from the config,
# the token stays root's. No internet needed.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir)
wimg=aiatest-ws-$$
trap 'docker rmi -f "$wimg" >/dev/null 2>&1; cleanup' EXIT

# --- baked tree
mkdir -p "$d/tree/scripts"
mkdir "$d/tree/.git"; echo "[core]" > "$d/tree/.git/config"
printf '# workspace\n' > "$d/tree/CLAUDE.md"; printf '#!/bin/sh\necho run-v1\n' > "$d/tree/scripts/run.sh"; chmod 755 "$d/tree/scripts/run.sh"
EX="$ROOT/deploy/container/workspace/Dockerfile.example"
if docker build -q -f "$EX" --build-arg "BASE_IMAGE=$IMAGE" --build-arg WORKSPACE_SRC=tree -t "$wimg" "$d" >/dev/null 2>&1; then ok "Dockerfile.example builds on the base image"
else fail "Dockerfile.example does not build"; exit 1; fi
check "the build fails when the marker is not in the tree" sh -c "! docker build -q -f '$EX' --build-arg 'BASE_IMAGE=$IMAGE' --build-arg WORKSPACE_SRC=tree --build-arg WORKSPACE_MARKER=absent.md -t $wimg-bad '$d' >/dev/null 2>&1"
W() { local name; name=$(newname "w$RANDOM"); CONTAINERS+=("$name"); docker run --rm --name "$name" "$@"; }   # W [docker args] <image> <command...>
check "the tree is root-owned and has no write bit" W --entrypoint "" "$wimg" sh -c 'test -z "$(find /opt/workspace ! -user root -o -perm /222)"'
check "the agent reads the tree and runs a script of it" W --user agent --entrypoint "" "$wimg" sh -c 'cat /opt/workspace/CLAUDE.md >/dev/null && [ "$(/opt/workspace/scripts/run.sh)" = run-v1 ]'
check "the agent cannot change, add or remove files in the tree" W --user agent --entrypoint "" "$wimg" sh -c '! (echo x >> /opt/workspace/CLAUDE.md) 2>/dev/null && ! touch /opt/workspace/new 2>/dev/null && ! touch /opt/workspace/scripts/new 2>/dev/null && ! rm -f /opt/workspace/scripts/run.sh 2>/dev/null && [ -e /opt/workspace/scripts/run.sh ]'
check "the marker and the work directory are set in the image" W --entrypoint "" "$wimg" sh -c '[ "$WORKSPACE_MARKER" = CLAUDE.md ] && [ "$AIA_BOT_WORKDIR" = /opt/workspace ] && /opt/aia-bot/workspace-sync.sh --check'
check "the baked tree has no .git (a snapshot, not a repository)" W --entrypoint "" "$wimg" sh -c '[ ! -e /opt/workspace/.git ]'
# a symlink out of the tree stops the build; one inside is fine
mkdir -p "$d/bad/scripts" "$d/good/scripts"
for t in bad good; do printf '# w\n' > "$d/$t/CLAUDE.md"; done
ln -s /etc/passwd "$d/bad/scripts/leak"; ln -s ../CLAUDE.md "$d/good/scripts/inside"
check "the build fails when a symlink leads out of the tree" sh -c "! docker build -q -f '$EX' --build-arg 'BASE_IMAGE=$IMAGE' --build-arg WORKSPACE_SRC=bad -t $wimg-bad '$d' >/dev/null 2>&1"
check "a symlink inside the tree is accepted" sh -c "docker build -q -f '$EX' --build-arg 'BASE_IMAGE=$IMAGE' --build-arg WORKSPACE_SRC=good -t $wimg-good '$d' >/dev/null 2>&1"
docker rmi -f "$wimg-good" >/dev/null 2>&1
check "the check fails when the marker is missing" W --entrypoint "" -e WORKSPACE_MARKER=absent.md "$wimg" sh -c '! /opt/aia-bot/workspace-sync.sh --check'
check "run-as passes the work directory to the agent" W --entrypoint "" -e AIA_BOT_WORKDIR=/opt/workspace "$wimg" sh -c '/opt/aia-bot/run-as.sh agent -- env | grep -q "^AIA_BOT_WORKDIR=/opt/workspace\$"'

# --- the fake git server: smart http over tls, basic auth with a token, a CA of its own
net=$(newname net); NETS+=("$net"); docker network create "$net" >/dev/null
mkdir "$d/conf" "$d/secrets" "$d/srv"
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$d/srv/key.pem" -out "$d/srv/crt.pem" -days 2 -subj /CN=git.test -addext subjectAltName=DNS:git.test >/dev/null 2>&1
chmod 644 "$d/srv/key.pem"; cp "$d/srv/crt.pem" "$d/conf/git-ca.pem"
cat > "$d/srv/server.py" <<'PY'
import os, ssl, base64, subprocess, http.server
TOKEN = base64.b64encode(b"x-access-token:tok-123").decode()
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def any(self):
        if self.headers.get("Authorization") != "Basic " + TOKEN:
            self.send_response(401); self.send_header("WWW-Authenticate", "Basic"); self.send_header("Content-Length", "0"); self.end_headers(); return
        path, _, q = self.path.partition("?")
        n = int(self.headers.get("Content-Length") or 0); body = self.rfile.read(n) if n else b""
        env = {"GIT_PROJECT_ROOT": "/srv", "GIT_HTTP_EXPORT_ALL": "1", "REQUEST_METHOD": self.command, "PATH_INFO": path, "QUERY_STRING": q,
               "CONTENT_TYPE": self.headers.get("Content-Type", ""), "CONTENT_LENGTH": str(n), "REMOTE_USER": "x", "PATH": os.environ["PATH"],
               "HTTP_CONTENT_ENCODING": self.headers.get("Content-Encoding", ""), "GIT_PROTOCOL": self.headers.get("Git-Protocol", "")}
        out = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True).stdout
        head, _, payload = out.partition(b"\r\n\r\n")
        status, hs = 200, []
        for l in head.decode().split("\r\n"):
            k, _, v = l.partition(":")
            if k.lower() == "status": status = int(v.split()[0])
            elif k: hs.append((k, v.strip()))
        self.send_response(status)
        for k, v in hs: self.send_header(k, v)
        self.send_header("Content-Length", str(len(payload))); self.end_headers(); self.wfile.write(payload)
    do_GET = do_POST = any
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain("/cfg/crt.pem", "/cfg/key.pem")
srv = http.server.ThreadingHTTPServer(("0.0.0.0", 8443), H); srv.socket = ctx.wrap_socket(srv.socket, server_side=True); srv.serve_forever()
PY
s=$(newname git); CONTAINERS+=("$s")
docker run -d --rm --name "$s" --network "$net" --network-alias git.test --network-alias other.test -v "$d/srv:/cfg:ro" --entrypoint "" "$IMAGE" sh -c '
  set -e; git init -q --bare -b main /srv/ws.git; git init -q -b main /w; cd /w; mkdir scripts
  echo "# ws" > CLAUDE.md; printf "#!/bin/sh\necho run-v1\n" > scripts/run.sh; git add -A
  git -c user.name=t -c user.email=t@t commit -qm v1; git push -q /srv/ws.git main
  git init -q -b main /b; cd /b; echo m > CLAUDE.md; ln -s /etc/passwd leak; git add -A
  git -c user.name=t -c user.email=t@t commit -qm bad; git init -q --bare -b main /srv/bad.git; git push -q /srv/bad.git main
  exec python3 /cfg/server.py' >/dev/null
for _ in $(seq 1 20); do docker exec "$s" sh -c 'curl -sk -o /dev/null https://localhost:8443/' 2>/dev/null && break; sleep 1; done

# --- the client: the allowlist knows only another host; the git host comes from workspace.conf
printf 'other.test:8080\n' > "$d/conf/allowlist.txt"
printf 'deepseek-key agent\ngit-token root\n' > "$d/conf/secrets.conf"
printf 'k' > "$d/secrets/deepseek-key"; printf 'tok-123' > "$d/secrets/git-token"
cat > "$d/conf/workspace.conf" <<'EOF'
WORKSPACE_GIT_URL=https://git.test:8443/ws.git
WORKSPACE_GIT_BRANCH=main
WORKSPACE_MARKER=CLAUDE.md
WORKSPACE_GIT_CA_FILE=/etc/aia-bot/git-ca.pem
EOF
C=(--network "$net" --cap-add NET_ADMIN --cap-add NET_RAW -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro")

check "without the sync variable the git host is not reachable" drun "${C[@]}" -- sh -c '/opt/aia-bot/init-firewall.sh && ! curl -sk -m 4 -o /dev/null https://git.test:8443/'
check "with the sync variable the host from the config is in the allowed set" drun "${C[@]}" -e AIA_BOT_WORKSPACE_SYNC=1 -- sh -c '/opt/aia-bot/init-firewall.sh && curl -sk -m 4 -o /dev/null -w "%{http_code}" https://git.test:8443/ | grep -q 401 && /opt/aia-bot/init-firewall.sh --selftest'
check "a git URL with credentials is refused" drun -e WORKSPACE_GIT_URL=https://user:pw@git.test/x.git -- sh -c '! /opt/aia-bot/workspace-sync.sh --print-host'
check "a bad WORKSPACE_GIT_USER is refused" drun "${C[@]}" -e WORKSPACE_GIT_USER="a'b;id" -- sh -c '/opt/aia-bot/install-secrets.sh && ! /opt/aia-bot/workspace-sync.sh sync'
check "a non-https git URL is refused" drun -e WORKSPACE_GIT_URL=http://git.test/x.git -- sh -c '! /opt/aia-bot/workspace-sync.sh --print-host'

out=$(drun "${C[@]}" -e AIA_BOT_WORKSPACE_SYNC=1 -- /opt/aia-bot/entrypoint.sh exec sh -c '
  cat /opt/workspace/CLAUDE.md; sh /opt/workspace/scripts/run.sh; stat -c "owner=%U" /opt/workspace/CLAUDE.md
  touch /opt/workspace/x 2>/dev/null && echo CAN_WRITE; cat /run/aia-secrets/git-token 2>/dev/null && echo CAN_READ_TOKEN
  git -C /opt/workspace log --oneline | wc -l; grep -rq tok-123 /opt/workspace/.git 2>/dev/null && echo TOKEN_IN_REPO; echo done' 2>&1)
case "$out" in *"# ws"*run-v1*owner=root*) ok "entrypoint: the tree is synced from git, root-owned, readable by the agent" ;; *) fail "sync via entrypoint: $out" ;; esac
case "$out" in *CAN_WRITE*|*CAN_READ_TOKEN*|*TOKEN_IN_REPO*) fail "the agent can write the tree, read the token, or the token is in the repository: $out" ;; *done*) ok "the agent cannot write the tree or read the git token; the token is not in the repository" ;; *) fail "no end marker: $out" ;; esac
case "$out" in *"
1
"*) ok "the pinned branch is fetched shallow (one commit)" ;; *) fail "history depth: $out" ;; esac

# the git host can be closed once the tree is in place
out=$(drun "${C[@]}" -e AIA_BOT_WORKSPACE_SYNC=1 -e WORKSPACE_FIREWALL_CLOSE_AFTER_SYNC=1 -- /opt/aia-bot/entrypoint.sh exec sh -c 'cat /opt/workspace/CLAUDE.md; curl -sk -m 4 -o /dev/null -w "git=%{http_code}\n" https://git.test:8443/' 2>&1)
case "$out" in *"# ws"*"git=000"*) ok "close after sync: the tree is there and the git host is no longer reachable" ;; *) fail "close after sync: $out" ;; esac
check "a symlink out of a synced tree stops the sync" drun "${C[@]}" -e AIA_BOT_WORKSPACE_SYNC=1 -e WORKSPACE_GIT_URL=https://git.test:8443/bad.git -- sh -c '/opt/aia-bot/init-firewall.sh && /opt/aia-bot/install-secrets.sh && ! /opt/aia-bot/workspace-sync.sh sync'

# a wrong token stops the container (fail closed)
mkdir "$d/secrets2"; printf 'k' > "$d/secrets2/deepseek-key"; printf 'wrong' > "$d/secrets2/git-token"
check "a wrong token: the entrypoint exits non-zero" drun --network "$net" --cap-add NET_ADMIN --cap-add NET_RAW -v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets2:/run/secrets:ro" -e AIA_BOT_WORKSPACE_SYNC=1 -- sh -c '! /opt/aia-bot/entrypoint.sh exec true'
check "a missing token file: the entrypoint exits non-zero" drun --network "$net" --cap-add NET_ADMIN --cap-add NET_RAW -v "$d/conf:/etc/aia-bot:ro" -e AIA_BOT_WORKSPACE_SYNC=1 -- sh -c '! /opt/aia-bot/entrypoint.sh exec true'

# the next start pulls the new commit of the pinned branch, and the tree is read-only again
c=$(newname cl); CONTAINERS+=("$c")
docker run -d --rm --name "$c" "${C[@]}" -e AIA_BOT_WORKSPACE_SYNC=1 --entrypoint "" "$IMAGE" sleep 300 >/dev/null
prep='/opt/aia-bot/init-firewall.sh && /opt/aia-bot/install-secrets.sh && /opt/aia-bot/workspace-sync.sh sync'
docker exec "$c" sh -c "$prep" >/dev/null 2>&1
docker exec "$s" sh -c 'cd /w && printf "#!/bin/sh\necho run-v2\n" > scripts/run.sh && git add -A && git -c user.name=t -c user.email=t@t commit -qm v2 && git push -q /srv/ws.git main'
check "the second sync pulls the new commit" sh -c "docker exec $c sh -c '$prep' >/dev/null 2>&1 && [ \"\$(docker exec $c sh /opt/workspace/scripts/run.sh)\" = run-v2 ]"
check "after the second sync the tree is still root-owned and read-only" docker exec "$c" sh -c 'test -z "$(find /opt/workspace ! -user root -o -perm /222)"'
exit "$FAILED"
