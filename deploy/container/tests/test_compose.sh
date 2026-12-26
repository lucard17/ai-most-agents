#!/usr/bin/env bash
# compose.example.yaml as written (read-only root, cap_drop ALL + the listed caps, tmpfs, mem/pids limits): the entrypoint
# must still come up, apply the firewall, install secrets and run the services. Paths are redirected to a temp dir.
. "$(dirname "$0")/lib.sh"; skip_without_docker; ensure_image
d=$(tmpdir); role=ct$$
mkdir -p "$d/etc/conf" "$d/etc/secrets" "$d/var/home" "$d/var/run" "$d/var/state"
sudo_chown() { docker run --rm -v "$d/var:/v" --entrypoint "" "$IMAGE" sh -c 'chown 1000:1000 /v/home /v/run /v/state'; }
sudo_chown
printf 'localhost\n' > "$d/etc/conf/allowlist.txt"
printf 'deepseek-key agent\n' > "$d/etc/conf/secrets.conf"; printf 'tok' > "$d/etc/secrets/deepseek-key"
printf 'dummy agent echo up >> /home/agent/dummy.log; sleep 1\n' > "$d/etc/conf/services.conf"
mkdir -p "$d/shared"
sed -e "s#/etc/aia-bot/_shared#$d/shared#g" -e "s#/etc/aia-bot/\${AIA_BOT_ROLE}#$d/etc#g" -e "s#/var/lib/aia-bot/\${AIA_BOT_ROLE}#$d/var#g" \
    "$ROOT/deploy/container/compose.example.yaml" > "$d/compose.yaml"
export AIA_BOT_ROLE=$role AIA_BOT_IMAGE=$IMAGE
CONTAINERS+=("aia-bot-$role")
trap 'docker compose -f "$d/compose.yaml" down >/dev/null 2>&1; cleanup' EXIT
check "compose file is valid" docker compose -f "$d/compose.yaml" config -q
docker compose -f "$d/compose.yaml" up -d >/dev/null 2>&1; sleep 8
c=aia-bot-$role
[ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ] && ok "the container is running" || { fail "not running: $(docker logs "$c" 2>&1 | tail -5)"; exit 1; }
check "firewall policy is DROP inside" docker exec "$c" sh -c 'iptables -S OUTPUT | grep -q "^-P OUTPUT DROP"'
check "root filesystem is read-only" docker exec "$c" sh -c '! touch /rootfs-test 2>/dev/null'
check "the managed settings are in place and root-owned" docker exec "$c" sh -c '[ "$(stat -c %U /etc/claude-code/managed-settings.json)" = root ]'
check "the agent service dir, home and bridge state are writable by the agent" docker exec --user agent "$c" sh -c 'touch /home/agent/x && touch /var/lib/aia/x && touch /var/lib/aimost/x'
check "the dummy service runs (restarted by the supervisor)" docker exec "$c" sh -c '[ "$(wc -l < /home/agent/dummy.log)" -ge 2 ]'
check "the container is not privileged and has no docker socket" sh -c "[ \"\$(docker inspect -f '{{.HostConfig.Privileged}}' $c)\" = false ] && ! docker inspect -f '{{json .Mounts}}' $c | grep -q docker.sock"
check "memory and pids limits are set" sh -c "[ \"\$(docker inspect -f '{{.HostConfig.Memory}}' $c)\" -gt 0 ] && [ \"\$(docker inspect -f '{{.HostConfig.PidsLimit}}' $c)\" -gt 0 ]"
exit "$FAILED"
