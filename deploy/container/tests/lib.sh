# Shared helpers of the container tests. Sourced, never run.
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
IMAGE=${AIA_TEST_IMAGE:-aia-bot-test:dev}
TMPS=(); CONTAINERS=(); NETS=()
FAILED=0

skip_without_docker() {
  if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
    echo "SKIP: docker is not available (or not reachable); the container tests need it"; exit 0
  fi
}
cleanup() {
  local c n d
  for c in "${CONTAINERS[@]:-}"; do [ -n "$c" ] && docker rm -f "$c" >/dev/null 2>&1; done
  for n in "${NETS[@]:-}"; do [ -n "$n" ] && docker network rm "$n" >/dev/null 2>&1; done
  for d in "${TMPS[@]:-}"; do [ -n "$d" ] && rm -rf "$d"; done
}
trap cleanup EXIT
ensure_image() {
  # always built from the working tree (the layer cache makes a repeat cheap): an image left from an earlier run would test old
  # code; run.sh builds once and tells the files so
  [ -n "${AIA_TEST_IMAGE_READY:-}" ] && docker image inspect "$IMAGE" >/dev/null 2>&1 && return 0
  echo "building $IMAGE ..."
  local pa=(); [ -n "${HTTPS_PROXY:-}" ] && pa=(--network host --build-arg "HTTPS_PROXY=$HTTPS_PROXY" --build-arg "HTTP_PROXY=${HTTP_PROXY:-$HTTPS_PROXY}")
  docker build -q "${pa[@]}" -f "$ROOT/deploy/container/Dockerfile" -t "$IMAGE" "$ROOT" >/dev/null || { echo "FAIL: image build"; exit 1; }
}
tmpdir() { local d; d=$(mktemp -d); chmod 755 "$d"; TMPS+=("$d"); echo "$d"; }
newname() { echo "aiatest-$$-$1"; }
ok()   { echo "  ok   $1"; }
fail() { echo "  FAIL $1"; FAILED=1; }
# check "<name>" <command...>: passes when the command succeeds
check() { local n=$1; shift; if "$@" >/dev/null 2>&1; then ok "$n"; else fail "$n"; fi; }
# run a one-off root container; the extra docker args come before "--", the command after
drun() {
  local pre=()
  while [ "$1" != -- ]; do pre+=("$1"); shift; done; shift
  local name; name=$(newname "r$RANDOM"); CONTAINERS+=("$name")
  docker run --rm --name "$name" "${pre[@]}" --entrypoint "" "$IMAGE" "$@"
}
