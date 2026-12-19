# Rehearse a release on one Docker host

Use this for local development. All published ports bind to IPv4 loopback.
The default database password is public and the API has no authentication.
Keep this stack off shared hosts. No registry, cloud account or cluster is needed.

## Build and run

Run from the repository root with Docker Engine, Compose v2 with
`up --wait-timeout`, Bash, curl and jq. Use the same shell for all steps.
Export any overrides in that shell so the scripts and Compose see the same ports.

```bash
export COMPOSE_PROJECT_NAME=ordanis-lab
export VITE_DATA_MODE=live
export CONSOLE_PORT=3000 HTTP_PORT=8080 RPC_PORT=9090 DB_PORT=5432
docker compose config --quiet
docker compose pull postgres
ORDANIS_TAG=lab-1 docker compose build
first=$(scripts/apply-release.sh lab-1) || exit 1
echo "$first"
```

By default Compose builds a showcase console that can mix sample and live data.
The live setting above takes effect **at build time** and keeps the UI on the real API.
Set `DB_PASSWORD` before first initialization if needed. PostgreSQL uses it when
creating a fresh data directory. Changing the variable later does not change an
existing role's password. Avoid printing resolved Compose configuration with secrets.

Gradle builds the Spring Boot jar and worker distribution in JDK stages.
The Java runtimes run with numeric non-root identities. Node installs the lockfile
and builds static assets served by nginx. Each application image carries its tag in
an OCI version label. Use a fresh tag for each build and keep old images until
rollback is no longer needed. Tags are mutable. Record the printed image IDs.

## What success means

1. Compose waits for PostgreSQL, then the coordinator's database-aware readiness
   endpoint. The worker and console start after the coordinator is ready.
2. The apply script compares each running application image ID against its local
   tag. It refuses to pull or rebuild missing rollback images.
3. [The smoke test](../scripts/check-release.sh) checks readiness and JVM metrics
   through nginx, registers the example workflow, starts it and polls its REST
   resource. It requires five successful tasks and an uppercase result of
   `INVOICE`. Passing an earlier run ID also validates the saved result.
   Each smoke test writes a definition version and run to the local database.

## Upgrade and rollback

Use the next compatible source revision for a real upgrade. With the same checkout,
the following steps exercise orchestration using two labeled builds of the same
source. They cannot establish compatibility across different schema versions.

```bash
ORDANIS_TAG=lab-2 docker compose build
docker compose down
second=$(scripts/apply-release.sh lab-2 "$first") || exit 1
scripts/apply-release.sh lab-1 "$second"
```

The ordinary `down` keeps the PostgreSQL volume. Reading the first run after
container recreation checks persistence. To recover after a failed candidate,
inspect logs and run `scripts/apply-release.sh lab-1 "$first"` if the old
application can still use the schema. Restore the earlier Compose configuration
too if service definitions changed. This procedure interrupts service and
does not undo migrations, cancel running jobs or reverse external effects.
Plan a database backup and a compatible migration before changing schemas.

## Observe and stop

```bash
docker compose ps
docker compose logs --tail 40 server worker
curl -fsS "http://127.0.0.1:$HTTP_PORT/actuator/health/liveness"
curl -fsS "http://127.0.0.1:$HTTP_PORT/actuator/health/readiness"
curl -fsS "http://127.0.0.1:$HTTP_PORT/actuator/prometheus" | grep '^jvm_memory_used_bytes{'
docker compose down
```

The server emits ECS JSON logs. Readiness includes database connectivity.
Liveness alone does not establish worker availability. The smoke test exercises
a real worker round trip. Prometheus exposition provides snapshots without a
scraper, alert rules or retained monitoring history.

[The PR workflow](../.github/workflows/deployment.yml) runs the same rehearsal
in an isolated Linux runner, checks for distinct image IDs and removes only its
own disposable volume. Check the run summary for actual verified run IDs.
This is a CI rehearsal. It does not publish images, deliver a release to users,
deploy a cloud environment or validate migrations between released versions.
