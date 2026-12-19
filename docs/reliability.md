# Lease behavior and failure measurements

Ordanis is a local workflow execution prototype. PostgreSQL holds execution state and workers communicate through gRPC. Delivery is at least once within a bounded retry policy. A task may run more than once, and exhausting attempts can fail its workflow.

## Corrections

| Severity | Problem | Change |
|---|---|---|
| High | An expired token could renew its lease or report progress before the recovery job reassigned it. | Reject writes after lease expiry and task deadline. Completion checks use database time under the task lock. |
| High | A requested lease could exceed the task's timeout. | Bound initial and renewed leases by the execution deadline. |
| Medium | Exponential SQL retry backoff overflowed at attempt 32. | Cap the exponent before multiplication. |
| Medium | Results could contain invalid JSON and fail later during reads. | Parse results before committing success. Blank results become an empty object. |
| Medium | Null task elements and malformed request bodies produced inconsistent errors. | Validate nested elements and return the shared error response structure. |

The persisted schema and public routes remain compatible. No schema migration was needed for these changes. Foreign keys, run/task uniqueness and existing claim indexes are in `V1__initial_schema.sql`. The SQL harness retains PostgreSQL EXPLAIN ANALYZE output in [plans.json](../experiments/results/sql/plans.json). The small fixture does not justify additional indexes. Worker listing still queries a task count per worker. Pagination, retention and large history queries need separate evaluation.

## Measured failure experiments

| Experiment | SQL harness | Spring Boot and gRPC |
|---|---:|---:|
| Workflows completed | 100 / 100 | 100 / 100 |
| Tasks completed | 1,000 / 1,000 | 1,000 / 1,000 |
| Concurrent workers | 4 | 4 |
| Controlled worker losses | 20 simulated disconnects | 20 process exits |
| Task redeliveries | 20 | 20 |
| Duplicate completion rejections | 20 | 20 |
| Stale completion rejections | No stale acknowledgements accepted | 20 |
| Expired heartbeats accepted | 0 | 0 |
| Permanently unfinished tasks | 0 | 0 |
| Duplicate simulated effects | 0 | 0 |
| Median redelivery delay | 6.27 s | 34.19 s |
| p95 redelivery delay | 6.33 s | 36.65 s |

The RPC experiment killed and restarted the coordinator JVM. Its measured restart interval was 26.69 seconds. The wall time for the measured task phase, including restart, was 53.51 seconds, giving 18.69 completed tasks per second for this artificial workload. It is not a general throughput estimate. The workers are Python RPC clients. The Java SDK is exercised separately by the native smoke command.

The SQL harness calls extracted production queries in four Python threads. It cannot establish Spring transaction or RPC correctness. The RPC experiment registers workflows via REST and calls the running Java server through gRPC. Both use a PostgreSQL table with a unique task ID for simulated effects. That sink demonstrates idempotency for one local write, not arbitrary business operations or external transactions. Neither experiment uses a third-party production deployment.

Raw observations are [SQL attempts](../experiments/results/sql/attempts.csv), [SQL summary](../experiments/results/sql/summary.json), [RPC attempts](../experiments/results/rpc/attempts.csv) and [RPC summary](../experiments/results/rpc/summary.json). The RPC sequence has five batches of four exiting workers followed by four workers that finish outstanding work. There are four simultaneous workers, not four worker identities in total. Controlled delays and recovery timing apply to one shared Linux host.

## Reproduction

Use Java 21, Gradle 8.14.3, Python 3.11+ and PostgreSQL 17. Start a fresh local database for each experiment. These programs write fixtures and require a disposable database.

```sh
gradle clean test :ordanis-server:bootJar :ordanis-example-worker:installDist
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r experiments/requirements.txt
mkdir -p experiments/stubs
python3 -m grpc_tools.protoc -I ordanis-protocol/src/main/proto \
  --python_out=experiments/stubs --grpc_python_out=experiments/stubs \
  ordanis-protocol/src/main/proto/worker_gateway.proto
export PYTHONPATH="$PWD/experiments/stubs"
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=ordanis PGDATABASE=ordanis_trial
export PGPASSWORD=ordanis
python3 experiments/recovery.py /tmp/ordanis-sql-new
python3 experiments/rpc_trial.py ordanis-server/build/libs/ordanis-server-0.1.0.jar /tmp/ordanis-rpc-new
```

The first command requires Docker for the default database tests. To run the same database tests against native PostgreSQL, create a fresh loopback database named `ordanis_test` and export `ORDANIS_TEST_DB_URL`, `ORDANIS_TEST_DB_USER` and optionally `ORDANIS_TEST_DB_PASSWORD` before `gradle test`. The tests truncate their fixtures before each case. The URL must use `127.0.0.1` and the test database name. In restricted environments Mockito may require starting the test JVM with its instrumentation agent. The execution package records this environment-specific setup.

The SQL harness creates a temporary schema and drops it on exit. The RPC program requires an empty public schema, creates workflow state and leaves trial data available for inspection. Use a newly created database for the RPC command. Do not rerun it on a populated database. The commands above were verified by their constituent builds and trials with equivalent local dependency paths. A fresh online dependency download remains dependent on network access.

## Lifecycle

```mermaid
stateDiagram-v2
  [*] --> BLOCKED
  BLOCKED --> QUEUED: Parents succeed
  QUEUED --> RUNNING: Claim and lease
  RETRY_WAIT --> RUNNING: Retry becomes available
  RUNNING --> SUCCEEDED: Valid token and result
  RUNNING --> RETRY_WAIT: Retryable failure or expiry
  RUNNING --> TIMED_OUT: Attempts exhausted
  RUNNING --> CANCELLED: Cancellation acknowledged
```

This diagram shows principal task transitions. Cancellation can also mark waiting tasks cancelled. Terminal workflow failure cancels unfinished dependents. Task validation helpers and database mutations implement different parts of the lifecycle, so the state helper alone is insufficient proof of persisted transitions.

## Remaining limits

The API and RPC listener have no authentication. Keep the Compose ports on loopback. A lease is an execution permission, not an external resource fencing token. A worker that cannot contact the coordinator may continue a side effect until its handler cooperates with cancellation. Use stable task-run identifiers and an atomic idempotent operation in the target system. There is no general exactly-once guarantee.

Database outages and cancellation during every possible claim/completion interleaving have not been exhaustively tested. An abrupt coordinator restart was exercised. Multi-coordinator deployment, sustained lock contention, physical host failures, network partitions and long-term retention were not evaluated. Correlation IDs and workflow-specific Prometheus counters remain absent. Actuator currently exposes JVM metrics and database-aware readiness. The local deployment rehearsal is documented separately and is not cloud experience.
