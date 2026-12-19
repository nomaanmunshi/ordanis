# Defend the workflow engine

## Follow one task

`WorkflowController` passes a request to `WorkflowService` and `WorkflowCompiler`. The compiler validates identifiers and references, then computes dependency levels with a queue. `RunService` creates task instances. `TaskLeaseDao` queues runnable tasks and atomically claims one with `FOR UPDATE SKIP LOCKED`. `WorkerGatewayService` translates gRPC requests. `TaskExecutionService` checks tokens and transactions before accepting completion. The example worker uses `WorkerClient` to execute Java handlers and report progress. `LeaseRecoveryService` periodically requeues expired attempts or fails exhausted workflows.

## Questions and answers

1. **Why compute indegrees?** `WorkflowCompiler` uses Kahn's algorithm to visit ready tasks and reduce their children's indegrees. A remaining unprocessed subgraph indicates a cycle. Compilation uses O(V+E) time and storage, apart from sorting error output.
2. **Does a parallel level force tasks to run simultaneously?** No. Levels identify dependency freedom. Available workers, capabilities, priority and slot limits determine execution.
3. **What prevents two claimers from taking the same row?** The claim CTE locks an eligible task with SKIP LOCKED and changes its state in the same statement. The service transaction also locks the worker to enforce its slot limit.
4. **Why does SKIP LOCKED matter?** A second claimant can choose another row instead of waiting on the first. It does not guarantee fairness or eliminate all contention.
5. **How is a deadline different from a lease?** A lease is renewable permission to own an attempt. A timeout bounds the entire attempt. The revised queries prevent a heartbeat from extending permission past that timeout.
6. **What if an expired worker finishes before recovery runs?** Completion compares state, worker, token and expiry using database time under a task lock. It rejects the stale result even if the row still says RUNNING.
7. **What changed in heartbeats?** SQL now includes expiry and deadline predicates. Previously a late heartbeat could resurrect permission before the recovery job ran.
8. **Does a worker ID prevent duplicate delivery?** No. An interrupted attempt can be assigned again. Token checks fence coordinator state changes, while external effects require separate idempotency.
9. **How did the experiment avoid duplicate effects?** Its sink uses a primary key on task-run ID and INSERT ON CONFLICT DO NOTHING. This is a deliberately controlled database effect.
10. **Why avoid exactly-once language?** An external side effect can commit before an acknowledgement is lost. Reassignment can repeat it. No transaction coordinates all arbitrary handler effects with the coordinator.
11. **How is backoff bounded?** Java RetryPolicy caps delays and SQL caps the exponent before arithmetic. Attempt 32 exposed an integer overflow in the earlier SQL.
12. **What happens when retries run out?** Recovery marks the task timed out and fails its workflow. Dependents are cancelled rather than running with missing results.
13. **How is cancellation implemented?** Pending tasks can be cancelled directly. Running tasks receive a cancellation flag through heartbeats and the worker interrupts the handler. Handlers must cooperate. Completion checks the flag under lock.
14. **Which clock governs ownership?** The coordinator uses PostgreSQL time for expiry checks. Worker timers use their local runtime to trigger heartbeat and interruption. Clock choices do not create a hard real-time guarantee.
15. **Why validate result JSON?** Successful results are read as JSON later. Rejecting invalid input before success avoids persisting an unreadable terminal result. Blank output becomes an empty object.
16. **What did restarting the coordinator prove?** The trial preserved workflow state across one JVM kill and restart and completed all work with redelivery. It does not prove availability under a database outage or multiple coordinators.
17. **Which database changes were justified?** Existing foreign keys and claim indexes cover the tested workload. The captured plans do not justify adding another index. Worker listing has an N+1 count pattern that should be measured before optimizing for large fleets.
18. **How do readiness and liveness differ here?** Readiness includes database connectivity. Neither endpoint confirms useful worker execution. The smoke script creates a five-task run, reads its results and validates an older run after restart.
19. **What does image rollback preserve?** The script checks local image IDs and reuses the PostgreSQL volume. It does not undo migrations, reverse side effects or guarantee compatibility between different schemas.
20. **How does the Java SDK shut down?** It stops polling, waits for task execution with a timeout, shuts down scheduled control work and closes the channel. A forced interruption can still cause later redelivery.

## Practical exercises

- Add a test where heartbeat races completion on one task. State which outcomes are legal before writing code.
- Introduce a database delay between claiming and returning the RPC response. Explain how the caller should retry after a timeout.
- Implement an idempotent local handler using an operation table keyed by task-run ID. Demonstrate two deliveries producing one effect.
- Add a cancellation test with one running task and a blocked child. Verify persisted states and that the child never begins.
- Read a claim plan with 10,000 waiting rows and explain whether a new index would help. Measure it before altering the schema.

Know every SQL predicate used by claim, heartbeat, completion and recovery before presenting this project. The full RPC trial uses Python workers, so also trace one handler through the Java SDK separately.
