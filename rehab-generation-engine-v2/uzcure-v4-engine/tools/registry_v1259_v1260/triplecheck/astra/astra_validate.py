"""Independent final assertions against raw inputs and final deliverable."""
import collections,datetime,gzip,hashlib,json,pathlib,py_compile,sys
from astra_verify import BASE,ROWS,ACTIVE,BY,RELS,LOCKS,status,norm,dump
def load(n):return json.loads((BASE/n).read_text(encoding='utf-8'))
out=load('astra_v1260_triplecheck_dups.json');checks=[]
def check(label,condition):
    assert condition,label
    checks.append(label)
before=load('astra_inputs_sha256_before.json')
check('All four input SHA-256 hashes unchanged at final validation',all(hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()==h for p,h in before.items()))
check('Input hashes agree with final JSON',all(out['inputs_sha256'][pathlib.Path(p).name]['before']==h==out['inputs_sha256'][pathlib.Path(p).name]['after'] for p,h in before.items()))
check('10539 raw rows, 10221 unique active IDs, 8259 offerable, 1962 pending',len(ROWS)==10539 and len(ACTIVE)==len({r['exercise_id'] for r in ACTIVE})==10221 and collections.Counter(status(r) for r in ACTIVE)=={'offerable':8259,'pending_review':1962})
check('Every dump row carries the post-v1260 remediation marker',all(r['updated_by']=='v1260_astra_fable_remediation' for r in ROWS))
ledger=load('astra_row_execution_coverage.json');check('Execution ledger covers each active row exactly once',len(ledger)==10221 and {x['exercise_id'] for x in ledger}=={x['exercise_id'] for x in ACTIVE})
check('Instruction-dose inventory covers all active rows',len(load('astra_instruction_dose_inventory.json'))==10221)
check('All 14123 relationships have active endpoints',len(RELS)==14123 and all(BY[e['source_exercise_id']]['is_active'] and BY[e['target_exercise_id']]['is_active'] for e in RELS))
check('All 957 owner locks still active, verified, same URL and content hash',len(LOCKS)==957 and all(BY[x['exercise_id']]['is_active'] and BY[x['exercise_id']]['video_status']=='verified' and BY[x['exercise_id']]['video_url']==x['review']['video_url'] and BY[x['exercise_id']]['video_content_sha256']==x['review']['content_sha256'] for x in LOCKS))
rawlines=(BASE/'live_pgvec_ge0968.tsv').read_text(encoding='utf-8').splitlines();tsv=[s.split('\t') for s in rawlines if len(s.split('\t'))==9];check('154 actual TSV pairs and one SET line',len(rawlines)==155 and len(tsv)==154 and rawlines[0]=='SET')
pairs=out['pair_adjudications'];candidates=load('astra_candidate_pairs.json');key=lambda p:tuple(sorted([p['id_a'],p['id_b']]))
check('All 190 candidates adjudicated exactly once',len(pairs)==190 and len({key(p) for p in pairs})==190 and {key(p) for p in pairs}=={key(p) for p in candidates})
check('All 154 TSV pairs included',all(tuple(sorted([p[1],p[5]])) in {key(x) for x in pairs} for p in tsv))
check('All three classifications accounted for',collections.Counter(p['classification'] for p in pairs)=={'CONFIRMED_TRUE_DUPLICATE':62,'KEEP_BOTH_VIDEO_PROTECTED':62,'CLINICALLY_DISTINCT':66})
check('All candidate sources agree with final JSON',{key(p):p['source'] for p in pairs}=={key(p):p['source'] for p in candidates})
check('All protected pairs really have two verified rows',all(BY[p['id_a']]['video_status']==BY[p['id_b']]['video_status']=='verified' for p in out['protected_video_pairs']))
check('No pair-level proposal retires a verified row',all(BY[p['retire_id']]['video_status']!='verified' for p in pairs if p['classification']=='CONFIRMED_TRUE_DUPLICATE'))
plan=out['adjudicated_duplicates'];retired={p['retire_id'] for p in plan}
check('60 unique retirements, no survivor also retired',len(plan)==len(retired)==60 and all(p['keep_id'] not in retired for p in plan))
check('Zero protected video retirements',all(BY[x]['video_status']!='verified' for x in retired) and not retired&{x['exercise_id'] for x in LOCKS})
left=[r for r in ACTIVE if r['exercise_id'] not in retired];specialties=collections.Counter(r['specialty'] for r in left if status(r)=='offerable')
check('10161 active remaining, above 10000; 8199 offerable and 1962 pending',len(left)==10161 and len(left)>10000 and collections.Counter(status(r) for r in left)=={'offerable':8199,'pending_review':1962})
check('All 37 specialties retain offerable rows and simulation agrees',len(specialties)==37 and min(specialties.values())>0 and dict(specialties)==out['constraints']['all_37_specialty_counts_after'])
pmids={str(x) for r in ACTIVE for x in r['evidence_pmids']};rec=load('astra_pubmed_records.json')
check('All 515 unique active PMIDs retrieved and audited',len(pmids)==515 and pmids==set(rec)=={x['pmid'] for x in out['evidence_audit']['all_515_pmid_results']})
sources=[s for r in ACTIVE for s in r['evidence_provenance']['verified_sources']]
check('All 27771 provenance source titles match current normalized PubMed metadata',len(sources)==27771 and all(norm(s['title'])==norm(rec[str(s['pmid'])]['title']) for s in sources))
check('All provenance source years match PubMed publication years',all(str(s['year']) in rec[str(s['pmid'])]['years'] for s in sources))
defects=out['clinical_defects'];check('Exact active IDs for all 5806 affected rows',len(defects)==len({x['exercise_id'] for x in defects})==5806 and all(BY[x['exercise_id']]['is_active'] for x in defects))
check('Clinical status counts agree with raw rows',collections.Counter(status(BY[x['exercise_id']]) for x in defects)=={'offerable':4386,'pending_review':1420})
check('Both requested outputs exist and JSON parses',all((BASE/n).is_file() for n in ['astra_v1260_triplecheck.md','astra_v1260_triplecheck_dups.json']))
for p in BASE.glob('astra_*.py'):py_compile.compile(str(p),doraise=True)
check('Every audit Python script compiles',True)
manifest={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in BASE.glob('astra_*.py')}
manifest.update({n:hashlib.sha256((BASE/n).read_bytes()).hexdigest() for n in ['astra_v1260_triplecheck.md','astra_v1260_triplecheck_dups.json']})
dump('astra_validation.json',{'validated_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'result':'PASS_EXECUTION_AND_INTEGRITY_CHECKS_NOT_CLINICAL_CLEARANCE','assertions_passed':len(checks),'checks':checks,'input_sha256_unchanged':before,'scripts_and_deliverables_sha256':manifest})
print(json.dumps({'assertions_passed':len(checks),'inputs_unchanged':True,'output_sizes':{n:(BASE/n).stat().st_size for n in ['astra_v1260_triplecheck.md','astra_v1260_triplecheck_dups.json']},'audit_verdict':out['verdict']},indent=2))
