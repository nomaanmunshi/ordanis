import re,pathlib,psycopg,uuid
p=pathlib.Path("ordanis-server/src/main")
s=next(p.glob('java/**/TaskLeaseDao.java')).read_text()
def extract(name):
 s0=s.split(" "+name+"(",1)[1].split('"""',2)[1]
 return re.sub(r'(?<!:):([a-zA-Z]+)',r'%(\1)s',s0)
c=psycopg.connect()
c.execute('create schema probe')
c.execute('set local search_path=probe')
for f in sorted(p.glob('resources/db/migration/*.sql')): c.execute(f.read_text())
c.execute("""insert into workflow_definitions values(gen_random_uuid(),'x',1,'{}',now(),0);
insert into workflow_task_definitions select gen_random_uuid(),id,'task','JAVA','test',1,40,30,'{}',0 from workflow_definitions;
insert into workflow_runs select gen_random_uuid(),id,'RUNNING','{}',null,now(),now(),null,0 from workflow_definitions;
insert into task_runs(id,workflow_run_id,task_definition_id,task_key,task_type,handler,status,priority,attempt,max_attempts,timeout_seconds,payload_json,available_at,created_at)
select gen_random_uuid(),r.id,d.id,'task','JAVA','test','QUEUED',1,0,40,30,'{}',now(),now() from workflow_runs r,workflow_task_definitions d""")
args=dict(workerId=uuid.uuid4(),leaseToken=uuid.uuid4(),leaseSeconds=60,capabilities='JAVA',percent=50,message='half',limit=100)
args['taskRunId']=c.execute(extract('lease'),args).fetchone()[0]
print('initial lease seconds',c.execute('select extract(epoch from (lease_until-started_at)) from task_runs').fetchone()[0])
c.execute("update task_runs set lease_until=now()-interval '1 second'")
print('progress on expired lease rows changed',c.execute(extract('reportProgress'),args).rowcount)
print('expired lease heartbeat rows changed',c.execute(extract('heartbeat'),args).rowcount)
c.execute("update task_runs set lease_until=now()-interval '1 second', attempt=32")
try:print('attempt 32 recovery',c.execute(extract('recoverExpired'),args).fetchone()[1])
except Exception as e:print(type(e).__name__,e)
c.rollback()
