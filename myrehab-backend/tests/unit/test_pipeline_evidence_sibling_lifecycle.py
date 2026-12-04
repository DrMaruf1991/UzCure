"""Independent exact5c1 reviewer counterexamples; no network/provider calls."""
import asyncio
from copy import deepcopy
import pytest
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointEvidenceRetriever,CheckpointExerciseRepo
from app.features.plan_generation.infrastructure.evidence_retriever import record_call_audit
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence,BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint,no_sleep
from tests.unit.test_october_policy_execution import POLICY,CASE


def test_failed_evidence_sibling_does_not_outlive_terminal_pipeline(monkeypatch):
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
  pipeline=CandidatePipeline(llm=CandidateRecoveryProvider(provider,store,sleep=no_sleep),evidence_retriever=retriever,exercise_repo=CheckpointExerciseRepo(BenchExerciseRepo(),store),policy=bundle_from_payload(POLICY),provider_name='openai')
  result=await pipeline.run(case_text=CASE,target_language='en',source_ids=['case_history'])
  assert result.disposition=='TECHNICAL_FAILURE' and result.failure=='evidence_source_unreachable'
  before=len(result.evidence_query_audit)
  release.set();await asyncio.wait_for(settled.wait(),2);await asyncio.sleep(0)
  print({'terminal':result.disposition,'late_completions':completed,'frozen_audit_rows':before,'actual_audit_rows':len(retriever.query_audit),'late_evidence_checkpoints':sum(k.startswith('evidence:')for k in store.entries)})
  assert not completed,'Sibling completed new retrieval and checkpoint after terminal outcome'
  assert not any(k.startswith('evidence:')for k in store.entries)
  assert result.evidence_query_audit==retriever.query_audit
  assert any(r.get('kind')=='sibling_settled'for r in result.evidence_query_audit)
 asyncio.run(exercise())



@pytest.mark.asyncio
@pytest.mark.parametrize('failure',[True,False])
async def test_retrieval_settles_cancelled_active_and_undispatched_siblings(failure):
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
   if query.query_id=='failure':raise EvidenceSourceUnreachable('synthetic')
   raise AssertionError('Queued sibling must never dispatch after terminal failure')
 pipeline=object.__new__(CandidatePipeline);pipeline._evidence=Evidence();pipeline._RETRIEVAL_CONCURRENCY=2 if failure else 1
 queries=[{'query_id':qid,'condition':'fixture '+qid,'status':'REQUIRED'}for qid in ['first','failure','queued']]
 task=asyncio.create_task(pipeline._retrieve(queries));await started.wait()
 if not failure:task.cancel()
 with pytest.raises(EvidenceSourceUnreachable if failure else asyncio.CancelledError):await task
 assert settled.is_set(),'Caller returned before cancellation cleanup settled'
 assert dispatched==(['first','failure']if failure else ['first'])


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
