#!/usr/bin/env bash
# Secrets by owner, and the clean environment of run-as.sh.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir); mkdir "$d/conf" "$d/secrets"
printf 'deepseek-key agent\nmm-token bridge optional\nabsent agent optional\n' > "$d/conf/secrets.conf"
printf 'k-agent-123' > "$d/secrets/deepseek-key"; printf 'k-bridge-456' > "$d/secrets/mm-token"
printf 'MY_PASSED\n' > "$d/conf/pass-env"
V=(-v "$d/conf:/etc/aia-bot:ro" -v "$d/secrets:/run/secrets:ro")
setup='/opt/aia-bot/install-secrets.sh'

check "installer: files 400 owned by their users, dir 711 root" drun "${V[@]}" -- sh -c "$setup && [ \"\$(stat -c %U:%a /run/aia-secrets/deepseek-key)\" = agent:400 ] && [ \"\$(stat -c %U:%a /run/aia-secrets/mm-token)\" = bridge:400 ] && [ \"\$(stat -c %U:%a /run/aia-secrets)\" = root:711 ] && [ ! -e /run/aia-secrets/absent ]"
check "the agent reads its own secret" drun "${V[@]}" -- sh -c "$setup && su agent -s /bin/sh -c 'cat /run/aia-secrets/deepseek-key' | grep -q k-agent-123"
check "the agent cannot read the bridge secret" drun "${V[@]}" -- sh -c "$setup && ! su agent -s /bin/sh -c 'cat /run/aia-secrets/mm-token'"
check "the agent cannot list the secrets directory" drun "${V[@]}" -- sh -c "$setup && ! su agent -s /bin/sh -c 'ls /run/aia-secrets'"
check "the bridge cannot read the agent secret" drun "${V[@]}" -- sh -c "$setup && ! su bridge -s /bin/sh -c 'cat /run/aia-secrets/deepseek-key'"
check "a required secret that is missing fails" drun -v "$d/conf:/etc/aia-bot:ro" -- sh -c "! $setup"

# run-as: the token only for the command that asks, nothing else of the container's environment
E=(-e CONTAINER_LEAK=leak1 -e MY_PASSED=pass1 -e DEEPSEEK_MODEL=m1 -e AWS_SECRET_ACCESS_KEY=leak2)
out=$(drun "${V[@]}" "${E[@]}" -- sh -c "$setup && /opt/aia-bot/run-as.sh --secret DEEPSEEK_API_KEY=deepseek-key agent -- env" 2>&1)
case "$out" in *DEEPSEEK_API_KEY=k-agent-123*) ok "run-as --secret: the token is in the command's environment" ;; *) fail "token missing: $out" ;; esac
case "$out" in *DEEPSEEK_MODEL=m1*MY_PASSED=pass1*|*MY_PASSED=pass1*DEEPSEEK_MODEL=m1*) ok "provider variable and pass-env name are passed" ;; *) fail "provider/pass-env variables not passed" ;; esac
case "$out" in *leak1*|*leak2*|*CONTAINER_LEAK*|*AWS_SECRET*) fail "other container environment leaked: $out" ;; *) ok "no other container environment reaches the command" ;; esac
out=$(drun "${V[@]}" "${E[@]}" -- sh -c "$setup && /opt/aia-bot/run-as.sh agent -- env" 2>&1)
case "$out" in *k-agent-123*|*DEEPSEEK_API_KEY*) fail "token present without --secret" ;; *) ok "without --secret the token is absent" ;; esac
out=$(drun "${V[@]}" -- sh -c "$setup && /opt/aia-bot/run-as.sh agent -- sh -c 'id -u; grep CapBnd /proc/self/status; grep NoNewPrivs /proc/self/status'" 2>&1)
case "$out" in *1000*"CapBnd:	0000000000000000"*"NoNewPrivs:	1"*) ok "dropped to uid 1000, no capabilities, no_new_privs" ;; *) fail "privilege drop: $out" ;; esac
out=$(drun "${V[@]}" -- sh -c "$setup && /opt/aia-bot/run-as.sh --secret X=mm-token agent -- env" 2>&1)
case "$out" in *k-bridge-456*) fail "the agent got the bridge secret" ;; *) ok "a secret of another owner is refused for the agent" ;; esac
exit "$FAILED"
