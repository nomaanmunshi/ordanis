#!/usr/bin/env bash
# Apply only previously built local images. Never rebuild a rollback target.
set -euo pipefail
cd "$(dirname "$0")/.."
export ORDANIS_TAG="${1:?Usage: scripts/apply-release.sh TAG [prior-run-id]}"
services=(server worker console)
docker compose config --quiet
for service in "${services[@]}"; do
  docker image inspect "ordanis-$service:$ORDANIS_TAG" >/dev/null
done
docker compose up -d --wait --wait-timeout 180 --no-build --pull never >&2
for service in "${services[@]}"; do
  current=$(docker compose ps -q "$service")
  actual=$(docker inspect -f '{{.Image}}' "$current")
  expected=$(docker image inspect -f '{{.Id}}' "ordanis-$service:$ORDANIS_TAG")
  if [[ $actual != "$expected" ]]; then
    echo "$service ran $actual instead of $expected" >&2
    exit 1
  fi
  echo "$service $actual" >&2
done
scripts/check-release.sh "${2:-}"
