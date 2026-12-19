#!/usr/bin/env bash
# Exercise the proxy, HTTP coordinator, worker and persisted task results.
set -euo pipefail
cd "$(dirname "$0")/.."
web="http://127.0.0.1:${CONSOLE_PORT:-3000}"
api="$web/api"
request() { curl --fail --silent --show-error --max-time 10 "$@"; }
post() { request -H "Content-Type: application/json" --data-binary "@$2" "$1"; }
complete() {
  jq -e --arg id "$1" '
    .id == $id and .status == "SUCCEEDED" and (.tasks | length) == 5 and
    all(.tasks[]; .status == "SUCCEEDED") and
    any(.tasks[]; .taskKey == "classify" and (.resultJson | fromjson).value == "INVOICE")
  ' >/dev/null || { echo "Run $1 failed persisted-result checks" >&2; return 1; }
}

request "$web/actuator/health/readiness" | jq -e '.status == "UP"' >/dev/null
request "$web/actuator/prometheus" | grep '^jvm_memory_used_bytes{' >/dev/null
if [[ -n ${1:-} ]]; then
  request "$api/runs/$1" | complete "$1"
  echo "Confirmed earlier run $1" >&2
fi
definition=$(post "$api/workflows" examples/document-workflow.json | jq -er .id)
run=$(post "$api/workflows/$definition/runs" examples/start-run.json | jq -er .id)
for ((i = 0; i < 60; i++)); do
  result=$(request "$api/runs/$run")
  case $(jq -er .status <<<"$result") in
    SUCCEEDED) complete "$run" <<<"$result"; echo "$run"; exit 0 ;;
    CREATED|RUNNING) sleep 1 ;;
    *) break ;;
  esac
done
echo "Run $run did not succeed" >&2
jq '{status, tasks: [.tasks[] | {taskKey,status,attempt}]}' <<<"$result" >&2
exit 1
