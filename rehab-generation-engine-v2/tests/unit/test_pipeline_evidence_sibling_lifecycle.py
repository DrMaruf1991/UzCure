"""Independent exact5c1 reviewer counterexamples; no network/provider calls.

No sibling search outlives the pipeline and nothing dispatches after the run
ends - under the source-gap contract (owner order 2026-10-09), where one
unreadable source is its question's gap rather than a terminal failure.
"""
import asyncio
from copy import deepcopy
import pytest
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointEvidenceRetriever,CheckpointExerciseRepo
from app.features.plan_generation.infrastructure.evidence_retriever import record_call_audit
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence,BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint,no_sleep
from tests.unit.test_october_policy_execution import POLICY,CASE


def test_failed_evidence_sibling_does_not_outlive_terminal_pipeline(monkeypatch):
 """The failure no longer ends the run (it is failed-first's gap), so the
 lifecycle guarantee holds at the evidence window: a sibling still searching
 when the window closes is cancelled and settled BEFORE the run returns, and
 nothing it does after the terminal outcome reaches the audit, the checkpoint
 or the pack."""
 monkeypatch.setattr(candidate_hooks,'AUTHORED_STATEMENT_COUNT',12)
 async def exercise():
  started,release,settled=asyncio.Event(),asyncio.Event(),asyncio.Event()
  store=MemoryCheckpoint();completed=[]
  class Evidence(BenchEvidence):
   async def retrieve(self,query):
    if query.query_id=='late-sibling':
     started.set()
     try:
      await release.wait()
      result=await super().retrieve(query)
      completed.append(query.query_id)
      record_call_audit({'kind':'late_finished','query_id':query.query_id})
      return result
     finally:
      record_call_audit({'kind':'sibling_settled','query_id':query.query_id})
      settled.set()
    await started.wait()
    raise EvidenceSourceUnreachable('synthetic source outage')
  def assess(req,value):
   value=candidate_hooks.assess(req,value);first=deepcopy(value['evidence_queries'][0]);first.update(query_id='late-sibling',status='REQUIRED');second=deepcopy(first);second.update(query_id='failed-first',condition='independent second synthetic condition');value['evidence_queries']=[first,second];return value
  provider=SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,'assess_patient_context':assess})
  retriever=CheckpointEvidenceRetriever(Evidence(),store)
  pipeline=CandidatePipeline(llm=CandidateRecoveryProvider(provider,store,sleep=no_sleep),evidence_retriever=retriever,exercise_repo=CheckpointExerciseRepo(BenchExerciseRepo(),store),policy=bundle_from_payload(POLICY),provider_name='openai',evidence_deadline_s=0.5)
  result=await pipeline.run(case_text=CASE,target_language='en',source_ids=['case_history'])
  # The outage is failed-first's gap; it does not stop the run.
  assert result.failure!='evidence_source_unreachable'
  # The sibling was cancelled at the window and settled inside the run.
  assert settled.is_set(),'Sibling search outlived the evidence window'
  gaps={g['query_id']:g for g in result.evidence_gaps}
  assert (gaps['failed-first']['source'],gaps['failed-first']['reason'])==('pubmed','source_unavailable')
  assert gaps['late-sibling']['reason']=='timeout'
  audit_after_run=deepcopy(retriever.query_audit);entries=deepcopy(store.entries)
  release.set();await asyncio.sleep(0.05)
  print({'terminal':result.disposition,'late_completions':completed,'audit_rows':len(audit_after_run),'actual_audit_rows':len(retriever.query_audit),'evidence_checkpoints':sorted(k for k in store.entries if k.startswith('evidence:'))})
  assert not completed,'Sibling completed new retrieval after the terminal outcome'
  # Nothing reaches the record after the run: same audit, same checkpoint.
  assert retriever.query_audit==audit_after_run
  assert store.entries==entries
  assert all(row in result.evidence_query_audit for row in retriever.query_audit)
  # The evidence checkpoints are failed-first's GAP (never zero hits) and the
  # server-derived conditional query of the one retrieval need (candidate 33:
  # Call 1 always states a need; registry_orchestration derives `gap:<need>`
  # before Author); the cancelled sibling froze nothing.
  frozen={next(r['query_id'] for r in v['audit']):v for k,v in store.entries.items() if k.startswith('evidence:')}
  assert set(frozen)=={'failed-first','gap:need-exercise'}, sorted(frozen)
  assert frozen['failed-first']['articles']==[]
  assert [(r['kind'],r['query_id']) for r in frozen['failed-first']['audit']]==[('evidence_source_gap','failed-first')]
  assert any(r.get('kind')=='sibling_settled' for r in result.evidence_query_audit)
  assert not any(r.get('kind')=='late_finished' for r in retriever.query_audit)
 asyncio.run(exercise())


@pytest.mark.asyncio
@pytest.mark.parametrize('failure',['source_gap','terminal','cancelled'])
async def test_retrieval_settles_cancelled_active_and_undispatched_siblings(failure):
 """A source GAP leaves its siblings running and the queued one dispatches (the
 window bounds them); a failure that is NOT a gap (a lost claim) and a caller's
 cancellation cancel and settle every active sibling and dispatch none queued."""
 started,settled=asyncio.Event(),asyncio.Event()
 dispatched=[]
 class Evidence:
  async def retrieve(self,query):
   dispatched.append(query.query_id)
   if query.query_id=='first':
    started.set()
    try:await asyncio.Event().wait()
    finally:
     await asyncio.sleep(.01)
     settled.set()
   if query.query_id=='failure':
    if failure=='source_gap':raise EvidenceSourceUnreachable('synthetic')
    raise PermissionAuthorityError('authority invalid',reasons=('WORKER_CLAIM_LOST',),source='pubmed/eutils-search')
   if failure=='source_gap':return []
   raise AssertionError('Queued sibling must never dispatch after terminal failure')
 pipeline=object.__new__(CandidatePipeline);pipeline._evidence=Evidence();pipeline._RETRIEVAL_CONCURRENCY=1 if failure=='cancelled' else 2
 queries=[{'query_id':qid,'condition':'fixture '+qid,'status':'REQUIRED'}for qid in ['first','failure','queued']]
 task=asyncio.create_task(pipeline._retrieve(queries,deadline_s=0.3 if failure=='source_gap' else None));await started.wait()
 if failure=='cancelled':
  task.cancel()
 if failure=='source_gap':
  assert await task==[]
  assert dispatched==['first','failure','queued']
  # The hung sibling was cancelled by the window, not by the gap, and settled.
  assert pipeline._retrieval_timed_out==['first']
  [gap]=[r for r in pipeline._evidence_pack_audit if r.get('kind')=='evidence_source_gap']
  assert (gap['query_id'],gap['reason'])==('failure','source_unavailable')
 else:
  with pytest.raises(PermissionAuthorityError if failure=='terminal' else asyncio.CancelledError):
   await task
  assert dispatched==(['first','failure']if failure=='terminal' else ['first'])
 assert settled.is_set(),'Caller returned before cancellation cleanup settled'


@pytest.mark.asyncio
async def test_successful_siblings_keep_order_without_cancellation():
 from app.features.plan_generation.application.ports import EvidenceArticle
 completed=[]
 class Evidence:
  async def retrieve(self,query):
   await asyncio.sleep(.005 if query.query_id=='first' else 0)
   completed.append(query.query_id)
   return [EvidenceArticle(pmid=query.query_id,title='Synthetic fixture',journal='Fixture',year='2026',url='https://example.invalid',passage='Synthetic passage')]
 pipeline=object.__new__(CandidatePipeline);pipeline._evidence=Evidence()
 result=await pipeline._retrieve([{'query_id':qid,'condition':'fixture '+qid,'status':'REQUIRED'}for qid in ['first','second']])
 assert completed==['second','first']
 assert [x.pmid for x in result]==['first','second']
