"""Run extracted Ordanis DAO statements against an isolated PostgreSQL schema.

The completion UPDATE models the Java guard. This harness deliberately skips
HTTP, JPA, gRPC and the Java scheduler. Only run against a disposable database.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from time import monotonic, sleep
from uuid import uuid4
import argparse
import csv
import json
import re
import threading
import psycopg

MAIN = Path('ordanis-server/src/main')
SOURCE = next(MAIN.glob('java/**/TaskLeaseDao.java')).read_text()


def statement(name):
    query = SOURCE.split(' ' + name + '(', 1)[1].split('"""', 2)[1]
    return re.sub(r'(?<!:):([a-zA-Z]+)', r'%(\1)s', query)


LEASE = statement('lease')
RENEW = statement('heartbeat')
RECOVER = statement('recoverExpired')
QUEUE = statement('queueAllReadyTasks')
FINISH = statement('markCompletedWorkflows')
COMPLETE = """
    UPDATE task_runs SET status='SUCCEEDED', result_json='{}',
        worker_id=null, lease_until=null, lease_token=null, finished_at=clock_timestamp()
    WHERE id=%(taskRunId)s AND status='RUNNING' AND worker_id=%(workerId)s
        AND lease_token=%(leaseToken)s AND lease_until>clock_timestamp()
        AND NOT cancellation_requested
"""


def seed(db):
    for migration in sorted(MAIN.glob('resources/db/migration/*.sql')):
        db.execute(migration.read_text())
    db.execute("""
        INSERT INTO workflow_definitions VALUES(gen_random_uuid(),'experiment',1,'{}',now(),0);
        INSERT INTO workflow_task_definitions
        SELECT gen_random_uuid(),id,'task'||i,'JAVA','echo',1,3,30,'{}',i-1
        FROM workflow_definitions,generate_series(1,10) i;
        INSERT INTO workflow_runs SELECT gen_random_uuid(),id,'RUNNING','{}',null,now(),now(),null,0
        FROM workflow_definitions,generate_series(1,100);
        INSERT INTO task_runs(id,workflow_run_id,task_definition_id,task_key,task_type,handler,
            status,priority,attempt,max_attempts,timeout_seconds,payload_json,available_at,created_at)
        SELECT gen_random_uuid(),r.id,d.id,d.task_key,'JAVA','echo',
            CASE WHEN d.execution_level=0 THEN 'QUEUED' ELSE 'BLOCKED' END,1,0,3,30,'{}',now(),now()
        FROM workflow_runs r CROSS JOIN workflow_task_definitions d;
        INSERT INTO task_run_dependencies
        SELECT gen_random_uuid(),t.workflow_run_id,t.id,p.id FROM task_runs t
        JOIN workflow_task_definitions d ON d.id=t.task_definition_id
        JOIN task_runs p ON p.workflow_run_id=t.workflow_run_id AND p.task_key='task'||d.execution_level;
        CREATE TABLE effects(task_id uuid PRIMARY KEY);
        CREATE TABLE deliveries(task_id uuid, attempt int, worker uuid, delivered timestamptz,
            failed boolean, PRIMARY KEY(task_id,attempt));
        ANALYZE task_runs;
    """)


def params(worker):
    return dict(workerId=worker, capabilities='JAVA', leaseToken=uuid4(), leaseSeconds=5)


def session(schema):
    return psycopg.connect(options='-c search_path=' + schema, autocommit=True)


def worker(schema, stop, failures):
    # A worker session ends after committing its external effect and before ack.
    stale = []
    duplicates = 0
    while not stop.is_set():
        identity = uuid4()
        with session(schema) as db:
            while not stop.is_set():
                args = params(identity)
                row = db.execute(LEASE, args).fetchone()
                if not row:
                    sleep(.02)
                    continue
                args['taskRunId'] = row[0]
                crash = failures > 0 and row[7] == 1
                with db.transaction():
                    db.execute('INSERT INTO deliveries VALUES (%s,%s,%s,clock_timestamp(),%s)',
                               (row[0], row[7], identity, crash))
                    db.execute('INSERT INTO effects VALUES(%s) ON CONFLICT DO NOTHING', (row[0],))
                if crash:
                    failures -= 1
                    stale.append(args)
                    break
                if db.execute(COMPLETE, args).rowcount != 1:
                    raise RuntimeError('live completion rejected')
                if duplicates < 5:
                    if db.execute(COMPLETE, args).rowcount:
                        raise RuntimeError('duplicate completion accepted')
                    duplicates += 1
    return stale, duplicates


def run(schema, out):
    with session(schema) as db:
        with db.transaction():
            seed(db)
        plan = 'EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '
        with db.transaction(force_rollback=True):
            plans = {label: db.execute(plan + query, args).fetchone()[0]
                     for label, query, args in [('claim', LEASE, params(uuid4())),
                                                 ('recovery', RECOVER, {'limit': 100})]}
        (out / 'plans.json').write_text(json.dumps(plans, indent=2))
    stop = threading.Event()
    start = monotonic()
    with ThreadPoolExecutor(max_workers=4) as pool:
        workers = [pool.submit(worker, schema, stop, 5) for _ in range(4)]
        db = session(schema)
        restarted = False
        try:
            while monotonic() - start < 120:
                if any(f.done() for f in workers):
                    next(f for f in workers if f.done()).result()
                if not restarted and db.execute('SELECT count(*) FROM deliveries WHERE failed').fetchone()[0] >= 20:
                    db.close()
                    db = session(schema)
                    restarted = True
                with db.transaction():
                    db.execute(RECOVER, {'limit': 100})
                    db.execute(QUEUE)
                    db.execute(FINISH)
                if db.execute("SELECT count(*) FROM workflow_runs WHERE status='SUCCEEDED'").fetchone()[0] == 100:
                    break
                sleep(.1)
        finally:
            stop.set()
            db.close()
    elapsed = monotonic() - start
    stale = [item for f in workers for item in f.result()[0]]
    with session(schema) as db:
        def scalar(sql):
            return db.execute(sql).fetchone()[0]

        stale_acks = sum(db.execute(COMPLETE, a).rowcount for a in stale)
        late_beats = sum(db.execute(RENEW, a).rowcount for a in stale)
        with (out / 'attempts.csv').open('w', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['task_id', 'attempt', 'worker', 'delivered_utc', 'lost_session', 'final_status'])
            writer.writerows(db.execute("""
                SELECT d.*,t.status FROM deliveries d JOIN task_runs t ON t.id=d.task_id
                ORDER BY delivered"""))
        times = [float(r[0]) for r in db.execute("""
            SELECT extract(epoch FROM b.delivered-a.delivered)
            FROM deliveries a JOIN deliveries b USING(task_id)
            WHERE a.failed AND b.attempt=a.attempt+1 ORDER BY 1""")]
        succeeded = scalar("SELECT count(*) FROM task_runs WHERE status='SUCCEEDED'")
        attempts = scalar('SELECT count(*) FROM deliveries')
        report = dict(postgres=db.info.server_version, workers=4, disconnected=len(stale),
                      scheduler_connection_restarted=restarted, elapsed_seconds=elapsed,
                      tasks_per_second=succeeded / elapsed, successful_tasks=succeeded,
                      successful_runs=scalar("SELECT count(*) FROM workflow_runs WHERE status='SUCCEEDED'"),
                      failed_runs=scalar("SELECT count(*) FROM workflow_runs WHERE status='FAILED'"),
                      missing_tasks=1000 - scalar('SELECT count(*) FROM task_runs'),
                      nonterminal=scalar("SELECT count(*) FROM task_runs WHERE status IN ('BLOCKED','QUEUED','RUNNING','RETRY_WAIT')"),
                      invalid_dependencies=scalar("""SELECT count(*) FROM task_run_dependencies d
                      JOIN task_runs p ON p.id=d.depends_on_task_run_id JOIN task_runs c ON c.id=d.task_run_id
                      WHERE c.started_at < p.finished_at OR p.finished_at IS NULL"""),
                      retries=scalar('SELECT sum(attempt-1) FROM task_runs'),
                      duplicate_deliveries=attempts - scalar('SELECT count(DISTINCT task_id) FROM deliveries'),
                      duplicate_acks_rejected=sum(f.result()[1] for f in workers),
                      late_heartbeats_accepted=late_beats, stale_acks_accepted=stale_acks,
                      duplicate_effects=scalar('SELECT count(*)-count(DISTINCT task_id) FROM effects'),
                      effects=scalar('SELECT count(*) FROM effects'),
                      median_seconds=median(times) if times else None,
                      p95_seconds=times[(95*len(times)-1)//100] if times else None,
                      redelivery_seconds=times)
        print(json.dumps(report, indent=2))
        (out / 'summary.json').write_text(json.dumps(report, indent=2) + '\n')
        if (succeeded != 1000 or report['successful_runs'] != 100 or report['effects'] != 1000
                or len(times) != 20 or late_beats or stale_acks or report['invalid_dependencies']
                or report['duplicate_deliveries'] != 20 or report['retries'] != 20):
            raise RuntimeError('Unexpected recovery result, inspect summary')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    out = parser.parse_args().output
    out.mkdir(parents=True, exist_ok=False)
    schema = 'recovery_' + uuid4().hex
    with psycopg.connect(autocommit=True) as db:
        db.execute('CREATE SCHEMA ' + schema)
        try:
            run(schema, out)
        finally:
            db.execute('DROP SCHEMA ' + schema + ' CASCADE')
