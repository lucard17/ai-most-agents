#!/usr/bin/env bash
# Run all container tests:  deploy/container/tests/run.sh   (builds the image once; removes it at the end)
# AIA_TEST_KEEP_IMAGE=1 keeps the image for the next run. AIA_TEST_JOBS=N files run at once (default 3; "network not found"
# means docker ran out of address pools: `docker network prune` or JOBS=1). Skips
# with a message when docker is missing.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
. "$here/lib.sh"
skip_without_docker
had=0; docker image inspect "$IMAGE" >/dev/null 2>&1 && had=1
ensure_image; export AIA_TEST_IMAGE_READY=1
# the files are independent (own containers, networks, temp dirs): AIA_TEST_JOBS of them at a time, each output printed whole
rc=0; logs=$(mktemp -d); TMPS+=("$logs")
one() { bash "$1" > "$2/$(basename "$1").log" 2>&1; r=$?; echo "== $(basename "$1")"; cat "$2/$(basename "$1").log"; return "$r"; }
export -f one
printf '%s\0' "$here"/test_*.sh | xargs -0 -P "${AIA_TEST_JOBS:-3}" -I{} bash -c 'out=$(one "$1" "$2"); r=$?; printf "%s\n" "$out"; exit "$r"' _ {} "$logs" || rc=1
[ "$had" = 1 ] || [ -n "${AIA_TEST_KEEP_IMAGE:-}" ] || docker rmi "$IMAGE" >/dev/null 2>&1
[ "$rc" = 0 ] && echo "ALL PASSED" || echo "SOME FAILED"
exit "$rc"
