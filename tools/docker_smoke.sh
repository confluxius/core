#!/bin/bash
# Smoke test of a built confluxius image, on a Linux host with Docker and sudo (the CI runner).
# usage: tools/docker_smoke.sh IMAGE
# Starts the image twice with three empty folders and checks: healthy, the UI answers, the start
# configuration was written once and kept, the setup code is in the log, confluxius runs as UID
# 1000 and owns every file of the folders.
set -euo pipefail
image=${1:?usage: docker_smoke.sh IMAGE}
name=confluxius-smoke-$$
work=$(mktemp -d)
cleanup() {
  docker rm -f "$name" > /dev/null 2>&1 || true
  sudo rm -rf "$work"
}
trap cleanup EXIT
mkdir "$work/config" "$work/data" "$work/backups"

fail() {
  echo "SMOKE FAILED: $*" >&2
  docker logs "$name" >&2 || true
  exit 1
}

start() {
  docker run -d --name "$name" --network host \
    -v "$work/config:/config" -v "$work/data:/data" -v "$work/backups:/backups" "$image" > /dev/null
}

wait_healthy() {
  local state=""
  for _ in $(seq 1 60); do
    state=$(docker inspect -f '{{.State.Health.Status}}' "$name" 2> /dev/null || echo gone)
    [ "$state" = healthy ] && return 0
    [ "$state" = gone ] && break
    sleep 2
  done
  fail "not healthy after 120 s (state: $state)"
}

start
wait_healthy
code=$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8470/)
[ "$code" = 200 ] || fail "the UI answers $code"
sudo grep -q 'setup_from_network: true' "$work/config/confluxius.yaml" ||
  fail "no start configuration"
# read whole first: `grep -q` ends at the first match, and with pipefail the broken pipe of
# `docker logs` would count as a failure
logs=$(docker logs "$name" 2>&1)
grep -Eq 'setup code [A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}' <<< "$logs" ||
  fail "the setup code is not in the log"
grep -q ':8470/' <<< "$logs" || fail "the address is not in the log"
uids=$(docker top "$name" -eo pid,uid,args | awk '/confluxius/ && !/entrypoint/ {print $2}' | sort -u)
[ "$uids" = 1000 ] || fail "confluxius runs with UID '$uids', not 1000"
foreign=$(sudo find "$work/config" "$work/data" "$work/backups" ! -uid 1000 | head -5)
[ -z "$foreign" ] || fail "not owned by UID 1000: $foreign"
echo "first start: ok"

docker stop -t 30 "$name" > /dev/null
docker rm "$name" > /dev/null
echo '# changed by the smoke test' | sudo tee -a "$work/config/confluxius.yaml" > /dev/null
before=$(sudo sha256sum "$work/config/confluxius.yaml")
start
wait_healthy
[ "$(sudo sha256sum "$work/config/confluxius.yaml")" = "$before" ] ||
  fail "the second start changed confluxius.yaml"
echo "second start: ok"
