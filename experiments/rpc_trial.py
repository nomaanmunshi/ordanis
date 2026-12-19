"""Ordanis JVM restart and RPC experiment. Use an EMPTY dedicated local database."""
import csv
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import grpc
import psycopg
import worker_gateway_pb2 as pb
from worker_gateway_pb2_grpc import WorkerGatewayStub

HTTP = 'http://127.0.0.1:18083'
RPC = '127.0.0.1:19093'
CLIENT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def request(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = urllib.request.Request(HTTP + path, data=data, headers={'Content-Type': 'application/json'})
    with CLIENT.open(req, timeout=30) as reply:
        return json.load(reply)


def start_server(jar):
    process = subprocess.Popen(['java', '-Xmx512m', '-jar', jar, '--server.port=18083',
                                '--server.address=127.0.0.1', '--ordanis.grpc-port=19093'],
                               stdout=sys.stderr, stderr=sys.stderr)
    try:
        until = time.monotonic() + 180
        while time.monotonic() < until:
            check(process.poll() is None, 'server failed to start')
            try:
                if request('/actuator/health/readiness')['status'] == 'UP':
                    return process
            except OSError:
                pass
            time.sleep(.5)
        raise TimeoutError('server readiness')
    except BaseException:
        process.kill()
        process.wait()
        raise


def reject_duplicate(stub, key):
    try:
        stub.CompleteTask(pb.CompleteTaskRequest(**key, result_json='99'), timeout=10)
    except grpc.RpcError as error:
        if error.code() == grpc.StatusCode.FAILED_PRECONDITION and 'lease' in error.details():
            return
        raise
    raise RuntimeError('invalid completion accepted')


def worker(crash):
    with grpc.insecure_channel(RPC) as channel, psycopg.connect(autocommit=True) as db:
        stub = WorkerGatewayStub(channel)
        identity = stub.RegisterWorker(pb.RegisterWorkerRequest(
            name='trial', capabilities=['TRIAL'], max_slots=1), timeout=15).worker_id
        until = time.monotonic() + 240
        while time.monotonic() < until:
            task = stub.LeaseTask(pb.LeaseTaskRequest(worker_id=identity, lease_seconds=5), timeout=20)
            if not task.found:
                if db.execute("SELECT count(*) FROM workflow_runs WHERE status='SUCCEEDED'").fetchone()[0] == 100:
                    return
                time.sleep(.1)
                continue
            key = dict(worker_id=identity, task_run_id=task.task_run_id, lease_token=task.lease_token)
            with db.transaction():
                db.execute('INSERT INTO trial_log VALUES(%s,%s,%s,clock_timestamp(),%s,%s)',
                           (task.task_run_id, task.attempt, identity, crash, task.lease_token))
                db.execute('INSERT INTO trial_effect VALUES(%s) ON CONFLICT DO NOTHING', (task.task_run_id,))
            if crash:
                os._exit(47)  # Deliberately lose the worker after the effect, before acknowledgement.
            result = stub.CompleteTask(pb.CompleteTaskRequest(**key, result_json='42'), timeout=20)
            check(result.accepted, 'completion rejected')
            if task.attempt > 1:
                reject_duplicate(stub, key)
                db.execute('INSERT INTO trial_rejected VALUES(%s)', (task.task_run_id,))
        raise TimeoutError('unfinished workers')


def batch(crash):
    args = [sys.executable, __file__, 'crash' if crash else 'work']
    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(lambda _: subprocess.run(args, timeout=300).returncode, range(4)))
    check(codes == [47 if crash else 0] * 4, str(codes))


def report(db, output, elapsed, downtime):
    def scalar(sql):
        return db.execute(sql).fetchone()[0]

    rows = db.execute("""SELECT l.id,l.attempt,l.worker,l.ts,l.crashed,t.status
        FROM trial_log l JOIN task_runs t USING(id) ORDER BY l.ts""").fetchall()
    with (output / 'attempts.csv').open('w',newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['task','attempt','worker','time','aborted','final_status'])
        writer.writerows(rows)
    delays = [float(r[0]) for r in db.execute("""SELECT extract(epoch FROM b.ts-a.ts)
        FROM trial_log a JOIN trial_log b USING(id)
        WHERE a.crashed AND b.attempt=a.attempt+1 ORDER BY 1""")]
    late_beats = 0
    stale = 0
    with grpc.insecure_channel(RPC) as channel:
        stub = WorkerGatewayStub(channel)
        for task, worker_id, token in db.execute("SELECT id,worker,token FROM trial_log WHERE crashed"):
            key = dict(worker_id=str(worker_id),task_run_id=str(task),lease_token=str(token))
            late_beats += stub.Heartbeat(pb.HeartbeatRequest(**key,lease_seconds=5),timeout=10).accepted
            reject_duplicate(stub,key)
            stale += 1
    success = scalar("SELECT count(*) FROM task_runs WHERE status='SUCCEEDED' AND result_json='42'")
    metrics = dict(elapsed_seconds=elapsed, coordinator_restart_seconds=downtime,
        tasks_per_second=success / elapsed, successful_tasks=success, attempts=len(rows),
        successful_runs=scalar("SELECT count(*) FROM workflow_runs WHERE status='SUCCEEDED'"),
        failed_runs=scalar("SELECT count(*) FROM workflow_runs WHERE status='FAILED'"),
        unfinished=scalar("SELECT count(*) FROM task_runs WHERE status IN ('RUNNING','QUEUED','BLOCKED','RETRY_WAIT')"),
        missing_tasks=1000-scalar("SELECT count(*) FROM task_runs"),
        invalid_edges=scalar("""SELECT count(*) FROM task_run_dependencies d
            JOIN task_runs c ON c.id=d.task_run_id JOIN task_runs p ON p.id=d.depends_on_task_run_id
            WHERE c.started_at < p.finished_at OR p.finished_at IS NULL"""),
        retries=scalar("SELECT sum(attempt-1) FROM task_runs"),
        duplicate_deliveries=len(rows)-scalar("SELECT count(DISTINCT id) FROM trial_log"),
        failed_workers=scalar('SELECT count(*) FROM trial_log WHERE crashed'),
        duplicate_completions_rejected=scalar("SELECT count(*) FROM trial_rejected"),
        stale_completions_rejected=stale, late_beats_accepted=late_beats,
        simulated_effects=scalar("SELECT count(*) FROM trial_effect"),
        duplicate_effects=scalar("SELECT count(*)-count(DISTINCT id) FROM trial_effect"),
        redelivery_seconds=delays, median_seconds=statistics.median(delays) if delays else None,
        p95_seconds=delays[(95*len(delays)-1)//100] if delays else None)
    print(json.dumps(metrics,indent=2))
    (output/'summary.json').write_text(json.dumps(metrics,indent=2)+'\n')
    check(success==1000 and metrics['successful_runs']==100 and metrics['simulated_effects']==1000
          and metrics['duplicate_deliveries']==20 and len(delays)==20 and stale==20
          and metrics['duplicate_completions_rejected']==20 and not late_beats
          and not metrics['invalid_edges'] and metrics['retries']==20, 'inspect summary')


def run(jar, output):
    output.mkdir(parents=True,exist_ok=False)
    with psycopg.connect(autocommit=True) as db:
        info = db.info
        check(info.host=='127.0.0.1' and info.dbname!='postgres', 'use local disposable database')
        check(not db.execute("SELECT count(*) FROM pg_tables WHERE schemaname='public'").fetchone()[0],
              'requires an empty public schema')
        os.environ.update(DB_URL=f'jdbc:postgresql://127.0.0.1:{info.port}/{info.dbname}',
                          DB_USER=info.user, DB_PASSWORD=os.getenv('PGPASSWORD',''))
        server = start_server(jar)
        try:
            db.execute("""CREATE TABLE trial_log(id uuid,attempt int,worker uuid,ts timestamptz,
                crashed boolean,token uuid,PRIMARY KEY(id,attempt));
                CREATE TABLE trial_effect(id uuid PRIMARY KEY);
                CREATE TABLE trial_rejected(id uuid PRIMARY KEY)""")
            tasks = [dict(id=f't{i}',type='TRIAL',handler='echo',dependsOn=[] if not i else [f't{i-1}'])
                     for i in range(10)]
            wid = request('/api/workflows',dict(name='trial',tasks=tasks))['id']
            for _ in range(100):
                request(f'/api/workflows/{wid}/runs',{})
            start = time.monotonic()
            for _ in range(5):
                batch(True)
            restart = time.monotonic()
            server.kill()
            server.wait()
            server = start_server(jar)
            downtime = time.monotonic()-restart
            batch(False)
            report(db,output,time.monotonic()-start,downtime)
        finally:
            server.terminate()
            server.wait(timeout=45)


if __name__ == '__main__':
    if sys.argv[1] in ('crash','work'):
        worker(sys.argv[1]=='crash')
    else:
        run(sys.argv[1],Path(sys.argv[2]))
