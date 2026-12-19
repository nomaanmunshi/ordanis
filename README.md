# Ordanis

Ordanis runs dependency-based workflows with a Java 21 coordinator, PostgreSQL state and gRPC workers. It demonstrates task claiming, retries and recovery when a worker disappears.

## Run locally

With Docker Engine and Compose v2 installed, run from the repository root.

```sh
docker compose up --build --wait
curl -fsS http://127.0.0.1:8080/actuator/health/readiness
curl -fsS http://127.0.0.1:8080/api/workflows
```

The console opens at http://127.0.0.1:3000. Its default showcase mode can mix samples and live data. Set `VITE_DATA_MODE=live` before building to use the real API. The database and application ports bind to loopback. This is a development environment with public default credentials and no API authentication.

## Architecture

```mermaid
flowchart TD
  Console["React console or REST client"] --> API["Spring Boot coordinator"]
  API --> DB["PostgreSQL state"]
  Workers["gRPC workers"] --> API
  API --> Recovery["Scheduled lease recovery"]
  Recovery --> DB
```

`ordanis-engine` validates dependency graphs and defines states. `ordanis-protocol` contains protobuf definitions. `ordanis-server` handles REST, persistence and worker RPCs. `ordanis-worker-sdk` polls, executes handlers and renews leases. `ordanis-example-worker` provides echo, uppercase and sleep handlers. `ordanis-console` contains the browser interface. A topological graph traversal takes O(V+E) time and space. Execution persists task and dependency rows, so database access also depends on the active workload and indexes.

Claims use PostgreSQL row locks and SKIP LOCKED. Workers receive a token and a deadline. An expired token cannot renew or complete a task. Recovery requeues unfinished work within the retry limit. Delivery is at least once, so handlers must tolerate repeated execution.

## Build and tests

Use JDK 21 and Gradle 8.14.3.

```sh
gradle clean test :ordanis-server:bootJar :ordanis-example-worker:installDist
cd ordanis-console
npm ci --no-audit --no-fund
npm test
npm run build
```

Default database tests start PostgreSQL through Testcontainers and require Docker. The same test class accepts a disposable native database as described in [reliability.md](docs/reliability.md). The browser tests use Playwright and require its Chromium runtime. CI builds backend and frontend, and a separate workflow rehearses Compose image changes and rollback. Hosted workflow results remain unverified until the branch is published and checked.

## Use the API

```sh
curl -fsS -H 'Content-Type: application/json' --data-binary @examples/document-workflow.json http://127.0.0.1:8080/api/workflows
```

Copy the returned workflow ID into the start-run route `POST /api/workflows/{id}/runs`, using `examples/start-run.json`. Read `GET /api/runs/{id}` for task state and send `POST /api/runs/{id}/cancel` to request cancellation. [Deployment instructions](docs/deployment.md) include a script that exercises these routes and checks the uppercase task result.

## Evidence and limits

A local RPC trial completed 100 workflows and 1,000 tasks after 20 worker process exits and one coordinator restart. It recorded 20 redeliveries, rejected 20 duplicate and 20 stale completion attempts and left no unfinished tasks. The controlled sink used unique task IDs to avoid repeated simulated effects. It does not establish exactly-once behavior for arbitrary handlers.

[Raw results and reproduction](docs/reliability.md) include the slower SQL and RPC timings, query plans, corrected expiry behavior and untested failure modes. [Interview exercises](docs/interview.md) trace the source and ownership decisions. [Deployment and rollback](docs/deployment.md) describes local images, readiness, persistence and CI rehearsal.

There is no authentication, external secrets service, general compensation engine or multi-coordinator validation. Schedules, credential pages and other planned console capabilities remain described in [missing-capabilities.md](docs/missing-capabilities.md). Local Docker usage does not establish cloud operating experience. Existing licenses and third-party attribution remain in their original files.
