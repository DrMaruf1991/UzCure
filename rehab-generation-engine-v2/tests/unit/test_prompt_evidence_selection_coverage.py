"""Retrieved source coverage is not a clinical applicability verdict."""
import pytest

from app.features.plan_generation.application.pipeline.sources import SourcesMixin
from app.features.plan_generation.application.ports import EvidenceArticle


@pytest.mark.asyncio
async def test_each_domain_has_an_explicit_prompt_selection_receipt():
    class Evidence:
        async def retrieve(self,query):
            return [EvidenceArticle(pmid=f'{query.query_id}{i}',title='fixture source',journal='j',year='2026',url='https://example.invalid',passage='fixture') for i in range(5)]
    pipeline=SourcesMixin()
    pipeline._evidence=Evidence()
    planned=[{'query_id':qid,'condition':qid,'domain':domain,'population':'assessor population'}
             for qid,domain in [('q1','exercise'),('q2','drug'),('q3','safety')]]
    pack=await pipeline._retrieve(planned)
    assert len(pack)==12
    assert {f'q{i}0' for i in (1,2,3)} <= {a.pmid for a in pack}
    audit=getattr(pipeline,'_evidence_pack_audit',[])
    assert len(audit)==3, 'retrieval totals must distinguish source results from prompt inclusion'
    for row in audit:
        qid=row['query_id']
        assert row['retrieved_evidence_ids']==[f'{qid}{i}' for i in range(5)]
        assert row['included_evidence_ids']==[f'{qid}{i}' for i in range(4)]
        assert row['excluded_evidence_ids']==[f'{qid}4']
        assert row['exclusion_reason']=='prompt_capacity'
        assert row['applicability_status']=='not_adjudicated'


def test_prompt_selection_receipts_reach_saved_generation_audit():
    import asyncio
    from tests.unit.test_evidence_is_bounded_cached_and_cited import _pipeline, CASE
    from tests.bench.fixtures import BenchEvidence
    outcome=asyncio.run(_pipeline(BenchEvidence()).run(case_text=CASE,target_language='en',source_ids=['src-1']))
    rows=[row for row in outcome.evidence_query_audit if row.get('kind')=='prompt_evidence_selection']
    assert rows
    assert all(row['applicability_status']=='not_adjudicated' for row in rows)
