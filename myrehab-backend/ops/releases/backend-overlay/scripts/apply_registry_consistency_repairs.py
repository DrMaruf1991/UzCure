"""Preview-only, atomic source-bound repair with a guarded rollback receipt.

This is operational consistency repair, never physician review/approval. No
provider, generation, embedding, or patient records are touched here.
"""
from __future__ import annotations
import argparse,datetime as dt,decimal,hashlib,json,os,pathlib,re
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from app.services.registry_consistency_repairs import load_repair_packet, load_repair_packet_v2


def selected_packet(version=1):
    if version == 1:
        return load_repair_packet()
    if version == 2:
        return load_repair_packet_v2()
    raise ValueError('UNSUPPORTED_PACKET_VERSION')

def serial(value):
    if isinstance(value,decimal.Decimal):return float(value)
    if isinstance(value,(dt.datetime,dt.date)):return value.isoformat()
    raise TypeError(type(value).__name__)

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=serial)

def same(a,b):return canonical(a)==canonical(b)

def guard_source(row,repair,*,after=False,version=True):
    expected={**repair['source'],**(repair['after'] if after else {})}
    for key,value in expected.items():
        if key=='version' and not version:continue
        if not same(row.get(key),value):raise ValueError(f"SOURCE_DRIFT:{repair['exercise_id']}:{key}")

def private_write(path,value):
    path=pathlib.Path(path)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w',encoding='utf8') as f:
        f.write(json.dumps(value,ensure_ascii=False,indent=2,default=serial));f.flush();os.fsync(f.fileno())

def main():
    p=argparse.ArgumentParser(description=__doc__)
    modes=p.add_mutually_exclusive_group(required=True)
    modes.add_argument('--check',action='store_true');modes.add_argument('--apply',action='store_true');modes.add_argument('--rollback',type=pathlib.Path)
    p.add_argument('--receipt',type=pathlib.Path);p.add_argument('--schema',default='public')
    p.add_argument('--packet-version',type=int,choices=(1,2),default=1)
    a=p.parse_args()
    if a.schema!='public' and not re.fullmatch(r'registry_repair_test_[a-z0-9_]+',a.schema):raise ValueError('UNAPPROVED_SCHEMA')
    url=make_url(os.environ['DATABASE_URL'])
    if url.database!='uzcure_preview' or url.host!='postgres':raise ValueError('PREVIEW_ONLY')
    if (a.apply or a.rollback) and a.receipt is None:raise ValueError('RECEIPT_REQUIRED')
    packet=selected_packet(a.packet_version);repairs=packet['repairs']
    packet_sha=hashlib.sha256(canonical(packet).encode()).hexdigest()
    engine=sa.create_engine(url,connect_args={'options':'-c lock_timeout=10000 -c statement_timeout=60000'})
    mode='rollback' if a.rollback else 'apply' if a.apply else 'check'
    report={'contract':'registry-consistency-execution/1','database':url.database,'schema':a.schema,'mode':mode,'packet_sha256':packet_sha,'timestamp':dt.datetime.now(dt.timezone.utc).isoformat(),'rows':[]}
    rollback=json.loads(a.rollback.read_text(encoding='utf-8')) if a.rollback else None
    if rollback and (rollback['packet_sha256']!=packet_sha or rollback['schema']!=a.schema or rollback['mode']!='apply'):raise ValueError('ROLLBACK_RECEIPT_MISMATCH')
    with engine.begin() as conn:
        conn.execute(sa.text('SELECT pg_advisory_xact_lock(1711202601)'))
        metadata=sa.MetaData()
        table=sa.Table('exercise_library',metadata,schema=a.schema,autoload_with=conn)
        audit=sa.Table('audit_logs',metadata,schema=a.schema,autoload_with=conn)
        ids=[r['exercise_id'] for r in repairs]
        found={r['exercise_id']:dict(r) for r in conn.execute(sa.select(table).where(table.c.exercise_id.in_(ids)).order_by(table.c.exercise_id).with_for_update()).mappings()}
        if set(found)!=set(ids):raise ValueError('MISSING_IDENTITIES')
        pending=[]
        rolled={r['exercise_id']:r for r in rollback['rows'] if r['status']=='changed'} if rollback else {}
        # Validate the ENTIRE batch before writing any record.
        for repair in repairs:
            eid=repair['exercise_id'];row=found[eid]
            if rollback:
                if eid not in rolled:continue
                previous=rolled[eid]
                guard_source(row,repair,after=True,version=False)
                if row['version']!=previous['after_version']:raise ValueError(f'ROLLBACK_VERSION_DRIFT:{eid}')
                values={k:previous['before'][k] for k in repair['before']}
                pending.append((repair,row,values))
            elif all(same(row[k],v) for k,v in repair['after'].items()):
                guard_source(row,repair,after=True,version=False)
                report['rows'].append({'exercise_id':eid,'status':'already_applied','version':row['version']})
            else:
                guard_source(row,repair)
                pending.append((repair,row,repair['after']))
        if a.check:
            report['would_change']=len(pending)
        else:
            for repair,before,values in pending:
                eid=repair['exercise_id']
                update={**values,'updated_by':'codex_registry_consistency_'+mode,'change_reason':'Source-preserving consistency repair; no clinical approval. Packet '+packet_sha[:16], 'updated_at':dt.datetime.now(dt.timezone.utc)}
                result=conn.execute(table.update().where(table.c.exercise_id==eid,table.c.version==before['version']).values(**update))
                if result.rowcount!=1:raise ValueError(f'CAS_FAILED:{eid}')
                after=dict(conn.execute(sa.select(table).where(table.c.exercise_id==eid)).mappings().one())
                if after['version']!=before['version']+1:raise ValueError(f'VERSION_TRIGGER_FAILED:{eid}')
                for key,value in values.items():
                    if not same(after[key],value):raise ValueError(f'WRITE_MISMATCH:{eid}:{key}')
                for key in ('instructions','display_name','canonical_name','is_active','approval_status','video_content_review','amount_requirement'):
                    if not same(before[key],after[key]):raise ValueError(f'PROTECTED_FIELD_CHANGED:{eid}:{key}')
                detail={'packet_sha256':packet_sha,'mode':mode,'before':{k:before[k] for k in values},'after':values,'before_version':before['version'],'after_version':after['version'],'clinical_approval':False}
                conn.execute(audit.insert().values(timestamp=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None),event_type='registry.consistency_repair',actor_role='system',resource_type='exercise_library',resource_id=eid,action=mode,detail=canonical(detail),success='true'))
                report['rows'].append({'exercise_id':eid,'status':'changed','before':before,'after_values':values,'after_version':after['version']})
            report['changed']=len(pending)
            # Receipt is durable before COMMIT; a failure rolls back all writes.
            private_write(a.receipt,report)
    print(json.dumps({k:v for k,v in report.items() if k!='rows'}|{'already_applied':sum(r['status']=='already_applied' for r in report['rows'])}))

if __name__=='__main__':main()
