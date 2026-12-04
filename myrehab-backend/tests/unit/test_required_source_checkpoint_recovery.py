"""Provider-free recovery through the worker's checkpoint adapters, not live proof."""
import asyncio
from copy import deepcopy

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever, CheckpointExerciseRepo, reset_for_retry,
)
from app.features.plan_generation.infrastructure.evidence_retriever import record_call_audit
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_candidate_durable_recovery import MemoryCheckpoint, no_sleep
from tests.unit.test_october_policy_execution import POLICY, CASE


def test_source_outage_retry_preserves_assessment_and_completed_sibling_search(monkeypatch):
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)

    async def exercise():
        written = asyncio.Event()
        class Store(MemoryCheckpoint):
            async def write(self, key, value):
                await super().write(key, value)
                if key.startswith('evidence:'): written.set()
        store = Store()

        class Evidence(BenchEvidence):
            fail = True
            dispatched = []
            async def retrieve(self, query):
                self.dispatched.append(query.query_id)
                if query.query_id == 'failed-query' and self.fail:
                    # Reproduce the captured ordering: one search completed
                    # before the independent required source exhausted 429s.
                    await written.wait()
                    record_call_audit({'kind': 'pubmed_search', 'query_id': query.query_id, 'http_status': 429})
                    raise EvidenceSourceUnreachable('synthetic captured ESummary429 exhaustion')
                result = await super().retrieve(query)
                record_call_audit({'kind': 'retrieval_summary', 'query_id': query.query_id, 'count': len(result)})
                return result
        evidence = Evidence()

        def assess(req, value):
            value = candidate_hooks.assess(req, value)
            first = deepcopy(value['evidence_queries'][0])
            first.update(query_id='successful-query', status='REQUIRED')
            second = deepcopy(first)
            second.update(query_id='failed-query', condition='independent second synthetic condition')
            value['evidence_queries'] = [first, second]
            return value

        provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, 'assess_patient_context': assess})
        registry = BenchExerciseRepo()
        async def run():
            wrapper = CheckpointEvidenceRetriever(evidence, store)
            pipeline = CandidatePipeline(
                llm=CandidateRecoveryProvider(provider, store, sleep=no_sleep),
                evidence_retriever=wrapper,
                exercise_repo=CheckpointExerciseRepo(registry, store),
                policy=bundle_from_payload(POLICY), provider_name='openai',
            )
            result = await pipeline.run(case_text=CASE, target_language='en', source_ids=['case_history'])
            return result, wrapper

        first, first_wrapper = await run()
        assert first.disposition == 'TECHNICAL_FAILURE'
        assert first.failure == 'evidence_source_unreachable'
        assert first.artifact is None
        assert [call.stage for call in provider.calls] == ['assess_patient_context']
        assert evidence.dispatched == ['successful-query', 'failed-query']
        assert len([key for key in store.entries if key.startswith('evidence:')]) == 1
        assert any(row.get('http_status') == 429 for row in first_wrapper.query_audit)

        document, resets, start = reset_for_retry({'entries': store.entries},
            error_code='EVIDENCE_SOURCE_UNREACHABLE', progress_step='retrieve_evidence')
        assert resets == [] and start is None
        assert document['entries'] == store.entries
        store.entries = document['entries']
        evidence.fail = False
        second, resumed_wrapper = await run()
        assert second.disposition == 'PROCEED', second.failure
        assert evidence.dispatched == ['successful-query', 'failed-query', 'failed-query']
        assert [call.stage for call in provider.calls] == [
            'assess_patient_context', 'author_grounded_rehabilitation_plan', 'verify_complete_artifact',
        ]
        assert len(second.logical_stages) == 3 and second.physical_calls == 2
        assert len([key for key in store.entries if key.startswith('evidence:')]) == 2
        assert any(row.get('query_id') == 'successful-query' and row.get('checkpoint_replay')
                   for row in resumed_wrapper.query_audit)
        assert not any(row.get('query_id') == 'failed-query' and row.get('checkpoint_replay')
                       for row in resumed_wrapper.query_audit)
    asyncio.run(exercise())
