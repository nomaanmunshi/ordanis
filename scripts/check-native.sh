#!/usr/bin/env bash
# Requires the built bootJar and installDist plus a fresh, isolated DB_URL.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${DB_URL:?Set DB_URL to an empty local PostgreSQL database}"
[[ "$DB_URL" == jdbc:postgresql://127.0.0.1:* ]] || exit 2
out=$(mktemp -d)
echo "Temporary runtime logs at $out" >&2
export CONSOLE_PORT=18084 ORDANIS_HOST=127.0.0.1 ORDANIS_PORT=19094
url=http://127.0.0.1:$CONSOLE_PORT/actuator
server='' worker=''
stop() {
  if [[ -n $worker ]]; then kill "$worker" || true; wait "$worker" || true; worker=''; fi
  if [[ -n $server ]]; then kill "$server" || true; wait "$server" || true; server=''; fi
}
trap stop EXIT
prior=''
for i in 1 2; do
  java -Xmx512m -jar ordanis-server/build/libs/ordanis-server-0.1.0.jar \
    --server.port="$CONSOLE_PORT" --server.address=127.0.0.1 --ordanis.grpc-port="$ORDANIS_PORT" \
    --logging.structured.format.console=ecs --spring.main.banner-mode=off >"$out/server-$i" 2>&1 &
  server=$!
  for ((t=0;t<180;t++)); do
    kill -0 "$server"
    if curl --max-time 3 -fs "$url/health/readiness" | jq -e '.status == "UP"' >/dev/null; then break; fi
    sleep 1
  done
  curl -fsS "$url/health/readiness" | jq -c .
  curl -fsS "$url/prometheus" | grep -c '^jvm_memory_used_bytes{'
  head -n1 "$out/server-$i" | jq -c '{level: (.["log.level"] // .log.level), logger: (.["log.logger"] // .log.logger)}'
  ordanis-example-worker/build/install/ordanis-example-worker/bin/ordanis-example-worker >"$out/worker-$i" 2>&1 &
  worker=$!
  prior=$(scripts/check-release.sh "$prior")
  echo "Successful workflow $prior"
  stop
done
