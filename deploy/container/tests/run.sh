#!/usr/bin/env bash
# Run all container tests:  deploy/container/tests/run.sh   (builds the image once; removes it at the end)
# AIA_TEST_KEEP_IMAGE=1 keeps the image for the next run. Skips with a message when docker is missing.
set -uo pipefail
here=$(cd "$(dirname "$0")" && pwd)
. "$here/lib.sh"
skip_without_docker
had=0; docker image inspect "$IMAGE" >/dev/null 2>&1 && had=1
ensure_image
rc=0
for t in "$here"/test_*.sh; do
  echo "== $(basename "$t")"
  bash "$t" || rc=1
done
[ "$had" = 1 ] || [ -n "${AIA_TEST_KEEP_IMAGE:-}" ] || docker rmi "$IMAGE" >/dev/null 2>&1
[ "$rc" = 0 ] && echo "ALL PASSED" || echo "SOME FAILED"
exit "$rc"
