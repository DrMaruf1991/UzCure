"""Provider-free recovery through the worker's checkpoint adapters, not live proof.

Under the source-gap contract (owner order 2026-10-09) a source outage is its
question's disclosed gap: the assessment and the completed sibling search are
kept, the gap is checkpointed as the question's answer, and a resumed attempt
replays both without re-asking either source or re-buying Call 1."""
import asyncio
from copy import deepcopy

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.features.plan_generation.infrastructure.candidate_checkpoint import (
    CheckpointEvidenceRetriever, CheckpointExerciseRepo,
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

        # Owner order 2026-10-09: the outage is failed-query's explicit gap,
        # not a stopped plan. The assessment and the completed sibling search
        # stand, and the plan is generated in exactly three calls.
        first, first_wrapper = await run()
        assert first.disposition == 'PROCEED', first.failure
        assert [call.stage for call in provider.calls] == [
            'assess_patient_context', 'author_grounded_rehabilitation_plan', 'verify_complete_artifact',
        ]
        assert evidence.dispatched == ['successful-query', 'failed-query', 'gap:need-exercise']  # candidate 33: the need's server-derived conditional query
        assert any(row.get('http_status') == 429 for row in first_wrapper.query_audit)
        [gap] = first.artifact['evidence_gaps']
        assert (gap['query_id'], gap['source'], gap['reason'], gap['scope']) == (
            'failed-query', 'pubmed', 'source_unavailable', 'question')
        [finding] = [f for f in first.findings if f.get('kind') == 'external_evidence_gap']
        assert finding['outcome'] == 'DOCTOR_ATTENTION' and finding['paths'] == [gap['gap_id']]
        assert first.artifact['requires_verification_findings_review'] is True
        selection = {row['query_id']: row for row in first.artifact['evidence_query_audit']
                     if row.get('kind') == 'prompt_evidence_selection'}
        assert selection['successful-query']['included_evidence_ids']
        assert selection['failed-query']['retrieved_evidence_ids'] == []
        # Both questions are checkpointed: the sibling's answer and the GAP
        # (never zero hits), so a resumed attempt replays the identical gap.
        frozen = {key: value for key, value in store.entries.items() if key.startswith('evidence:')}
        assert len(frozen) == 3  # successful, failed gap, and the need's conditional query (candidate 33)
        [gap_entry] = [v for v in frozen.values() if any(r.get('kind') == 'evidence_source_gap' for r in v['audit'])]
        assert gap_entry['articles'] == [] and gap_entry['audit'][0]['query_id'] == 'failed-query'

        # The attempt is interrupted after retrieval, before Call 2 completed
        # (a worker restart): the resume keeps the assessment and both
        # questions' recorded answers, buys only Calls 2 and 3, never re-asks
        # either source, and discloses the identical gap.
        store.entries = {key: value for key, value in store.entries.items()
                         if not key.startswith(('llm:author_grounded_rehabilitation_plan',
                                                'llm:verify_complete_artifact',
                                                'retry:author', 'retry:verify'))}
        evidence.fail = False
        second, resumed_wrapper = await run()
        assert second.disposition == 'PROCEED', second.failure
        assert evidence.dispatched == ['successful-query', 'failed-query', 'gap:need-exercise']  # candidate 33: the need's server-derived conditional query
        assert len(second.logical_stages) == 3 and second.physical_calls == 2
        assert [g['gap_id'] for g in second.artifact['evidence_gaps']] == [gap['gap_id']]
        assert len([key for key in store.entries if key.startswith('evidence:')]) == 3  # candidate 33: the need's conditional query is checkpointed too
        assert any(row.get('query_id') == 'successful-query' and row.get('checkpoint_replay')
                   for row in resumed_wrapper.query_audit)
        assert any(row.get('query_id') == 'failed-query' and row.get('kind') == 'evidence_source_gap'
                   and row.get('checkpoint_replay') for row in resumed_wrapper.query_audit)

        # A NEW generation asks the source afresh: with the source back, the
        # question is answered and no gap remains.
        store.entries = {}
        third, _ = await run()
        assert third.disposition == 'PROCEED', third.failure
        assert evidence.dispatched == ['successful-query', 'failed-query', 'gap:need-exercise', 'successful-query', 'failed-query', 'gap:need-exercise']
        assert third.artifact['evidence_gaps'] == []
    asyncio.run(exercise())
