package dev.ordanis.server.persistence;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.testcontainers.containers.PostgreSQLContainer;
import org.junit.jupiter.api.AfterAll;

import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(properties = "ordanis.scheduler.recovery-interval-ms=3600000")
class TaskLeaseDaoIntegrationTest {
    static PostgreSQLContainer<?> postgres;

    @DynamicPropertySource
    static void database(DynamicPropertyRegistry registry) {
        String url = System.getenv("ORDANIS_TEST_DB_URL");
        if (url == null) {
            postgres = new PostgreSQLContainer<>("postgres:17-alpine");
            postgres.start();
            registry.add("spring.datasource.url", postgres::getJdbcUrl);
            registry.add("spring.datasource.username", postgres::getUsername);
            registry.add("spring.datasource.password", postgres::getPassword);
        } else {
            if (!url.startsWith("jdbc:postgresql://127.0.0.1:") || !url.endsWith("/ordanis_test")) {
                throw new IllegalArgumentException("Use an isolated local ordanis_test database");
            }
            registry.add("spring.datasource.url", () -> url);
            registry.add("spring.datasource.username", () -> System.getenv("ORDANIS_TEST_DB_USER"));
            registry.add("spring.datasource.password", () -> System.getenv().getOrDefault("ORDANIS_TEST_DB_PASSWORD", ""));
        }
        registry.add("ordanis.grpc-port", () -> 0);
    }

    @AfterAll
    static void stopDatabase() {
        if (postgres != null) postgres.stop();
    }

    private static final ObjectMapper JSON = new ObjectMapper();

    @Autowired TaskLeaseDao taskLeaseDao;
    @Autowired dev.ordanis.server.service.TaskExecutionService execution;
    @Autowired JdbcTemplate jdbc;
    @Autowired dev.ordanis.server.service.RunService runs;

    UUID workflow;
    UUID run;
    UUID task;

    @BeforeEach
    void seed() {
        jdbc.execute("TRUNCATE worker_nodes, task_run_dependencies, task_runs, workflow_runs, " +
                "workflow_task_dependencies, workflow_task_definitions, workflow_definitions CASCADE");

        workflow = UUID.randomUUID();
        UUID definition = UUID.randomUUID();
        run = UUID.randomUUID();
        task = UUID.randomUUID();
        Instant now = Instant.now();

        jdbc.update("INSERT INTO workflow_definitions VALUES (?, ?, ?, ?, ?, ?)",
                workflow, "test", 1, "{}", Timestamp.from(now), 0L);
        jdbc.update("INSERT INTO workflow_task_definitions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                definition, workflow, "task", "JAVA", "echo", 1, 3, 30, "{}", 0);
        jdbc.update("INSERT INTO workflow_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                run, workflow, "RUNNING", "{}", null, Timestamp.from(now), Timestamp.from(now), null, 0L);
        jdbc.update("""
                INSERT INTO task_runs (
                    id, workflow_run_id, task_definition_id, task_key, task_type, handler,
                    status, priority, attempt, max_attempts, timeout_seconds, payload_json,
                    available_at, cancellation_requested, progress, created_at, entity_version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, task, run, definition, "task", "JAVA", "echo", "QUEUED", 1, 0, 3, 30,
                "{}", Timestamp.from(now), false, 0, Timestamp.from(now), 0L);
    }

    @Test
    void dependencyResultsAreIncludedInLeasedPayload() throws Exception {
        jdbc.update("UPDATE task_runs SET status = 'SUCCEEDED', result_json = ?, finished_at = now() WHERE id = ?",
                "{\"value\":\"done\"}", task);

        UUID childDefinition = UUID.randomUUID();
        UUID childTask = UUID.randomUUID();
        jdbc.update("INSERT INTO workflow_task_definitions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                childDefinition, workflow, "child", "JAVA", "echo", 1, 3, 30, "{}", 1);
        jdbc.update("""
                INSERT INTO task_runs (
                    id, workflow_run_id, task_definition_id, task_key, task_type, handler,
                    status, priority, attempt, max_attempts, timeout_seconds, payload_json,
                    available_at, cancellation_requested, progress, created_at, entity_version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, now(), false, 0, now(), 0)
                """, childTask, run, childDefinition, "child", "JAVA", "echo", "QUEUED", 1, 0, 3, 30, "{}");
        jdbc.update("INSERT INTO task_run_dependencies VALUES (?, ?, ?, ?)",
                UUID.randomUUID(), run, childTask, task);

        var lease = taskLeaseDao.lease(UUID.randomUUID(), List.of("JAVA"), Duration.ofSeconds(30))
                .orElseThrow();
        assertThat(JSON.readTree(lease.payloadJson()).path("dependencies").path("task").path("value").asText())
                .isEqualTo("done");
    }

    @Test
    void oneTaskCannotBeLeasedTwice() {
        var first = taskLeaseDao.lease(UUID.randomUUID(), List.of("JAVA"), Duration.ofSeconds(30));
        var second = taskLeaseDao.lease(UUID.randomUUID(), List.of("JAVA"), Duration.ofSeconds(30));

        assertThat(first).isPresent();
        assertThat(second).isEmpty();
        assertThat(first.orElseThrow().attempt()).isEqualTo(1);
    }

    @Test
    void expiredLeaseCannotBeRenewedOrMakeProgressBeforeRecovery() {
        var worker = UUID.randomUUID();
        var lease = taskLeaseDao.lease(worker, List.of("JAVA"), Duration.ofSeconds(60)).orElseThrow();
        var deadline = jdbc.queryForObject("SELECT started_at + interval '30 seconds' FROM task_runs WHERE id = ?",
                Timestamp.class, task);
        assertThat(lease.leaseUntil()).isEqualTo(deadline.toInstant());
        jdbc.update("UPDATE task_runs SET lease_until = now() - interval '1 second' WHERE id = ?", task);
        assertThat(taskLeaseDao.heartbeat(worker, task, lease.leaseToken(), Duration.ofSeconds(10))).isEmpty();
        assertThat(taskLeaseDao.reportProgress(worker, task, lease.leaseToken(), 50, "late")).isFalse();
        org.assertj.core.api.Assertions.assertThatThrownBy(
                () -> execution.complete(worker, task, lease.leaseToken(), "{}"))
                .isInstanceOf(IllegalStateException.class);
    }

    @Test
    void recoveryCapsBackoffBeforeIntegerOverflow() {
        var worker = UUID.randomUUID();
        taskLeaseDao.lease(worker, List.of("JAVA"), Duration.ofSeconds(30)).orElseThrow();
        jdbc.update("""
                UPDATE task_runs SET lease_until = now() - interval '1 second',
                    attempt = 32, max_attempts = 40 WHERE id = ?
                """, task);
        assertThat(taskLeaseDao.recoverExpired(10)).extracting(TaskLeaseDao.RecoveryResult::status)
                .containsExactly(dev.ordanis.engine.state.TaskStatus.RETRY_WAIT);
        assertThat(jdbc.queryForObject("""
                SELECT available_at > now() AND available_at <= now() + interval '30 seconds'
                FROM task_runs WHERE id = ?
                """, Boolean.class, task)).isTrue();
    }

    @Test
    void staleTokenAndDuplicateCompletionCannotOverwriteResult() {
        var worker = UUID.randomUUID();
        var old = taskLeaseDao.lease(worker, List.of("JAVA"), Duration.ofSeconds(30)).orElseThrow();
        jdbc.update("UPDATE task_runs SET lease_until = now() - interval '1 second' WHERE id = ?", task);
        taskLeaseDao.recoverExpired(1);
        jdbc.update("UPDATE task_runs SET available_at = now() WHERE id = ?", task);
        var current = taskLeaseDao.lease(worker, List.of("JAVA"), Duration.ofSeconds(30)).orElseThrow();
        org.assertj.core.api.Assertions.assertThatThrownBy(
                () -> execution.complete(worker, task, old.leaseToken(), "{}"))
                .isInstanceOf(IllegalStateException.class);
        execution.complete(worker, task, current.leaseToken(), "42");
        org.assertj.core.api.Assertions.assertThatThrownBy(
                () -> execution.complete(worker, task, current.leaseToken(), "99"))
                .isInstanceOf(IllegalStateException.class);
        assertThat(jdbc.queryForObject("SELECT result_json FROM task_runs WHERE id = ?", String.class, task))
                .isEqualTo("42");
    }

    @Test
    void competingClaimsHaveOneWinner() throws Exception {
        var gate = new java.util.concurrent.CyclicBarrier(4);
        try (var pool = java.util.concurrent.Executors.newFixedThreadPool(4)) {
            var claims = new java.util.ArrayList<java.util.concurrent.Future<Boolean>>();
            for (int i = 0; i < 4; i++) {
                claims.add(pool.submit(() -> {
                    gate.await(10, java.util.concurrent.TimeUnit.SECONDS);
                    return taskLeaseDao.lease(UUID.randomUUID(), List.of("JAVA"), Duration.ofSeconds(30)).isPresent();
                }));
            }
            int won = 0;
            for (var claim : claims) if (claim.get(15, java.util.concurrent.TimeUnit.SECONDS)) won++;
            assertThat(won).isEqualTo(1);
        }
    }

    @Test
    void cancelWhileRunningRejectsTheLateResult() {
        var worker = UUID.randomUUID();
        var lease = taskLeaseDao.lease(worker, List.of("JAVA"), Duration.ofSeconds(30)).orElseThrow();
        runs.cancel(run);
        execution.complete(worker, task, lease.leaseToken(), "42");
        assertThat(jdbc.queryForObject("SELECT status FROM task_runs WHERE id=?", String.class, task))
                .isEqualTo("CANCELLED");
        assertThat(jdbc.queryForObject("SELECT result_json FROM task_runs WHERE id=?", String.class, task))
                .isNull();
    }

    @Test
    void retryBudgetExhaustionFailsRunAndInvalidJsonRollsBack() {
        jdbc.update("UPDATE task_runs SET max_attempts=1 WHERE id=?", task);
        var worker = UUID.randomUUID();
        var lease = taskLeaseDao.lease(worker, List.of("JAVA"), Duration.ofSeconds(30)).orElseThrow();
        org.assertj.core.api.Assertions.assertThatThrownBy(
                () -> execution.complete(worker, task, lease.leaseToken(), "42 43"))
                .isInstanceOf(IllegalArgumentException.class);
        execution.fail(worker, task, lease.leaseToken(), "failed", true);
        assertThat(jdbc.queryForObject("SELECT status FROM workflow_runs WHERE id=?", String.class, run))
                .isEqualTo("FAILED");
        assertThat(taskLeaseDao.lease(worker, List.of("JAVA"), Duration.ofSeconds(30))).isEmpty();
    }
}
