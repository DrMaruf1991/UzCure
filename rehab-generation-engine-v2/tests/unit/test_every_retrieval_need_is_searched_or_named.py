"""SILENT-6: a registry need Call 1 named is searched, or the doctor is told it was not.

Root (registry_orchestration.retrieval_needs): a second need with an id already
used was dropped ("the first wins"), and needs beyond MAX_RETRIEVAL_NEEDS were
cut, before the retrieval service saw them; the service's own audit field
`needs_dropped_over_limit` therefore always read 0. Neither drop reached a
finding, the audit or a log: an exercise need of the patient was never searched
and nothing said so.
"""

from __future__ import annotations

from app.features.plan_generation.application.pipeline import registry_orchestration as ro


def _rows(n, start=0):
    return [{"need_id": f"n{i}", "query": f"need {i}", "origin_ids": []} for i in range(start, start + n)]


def test_a_reused_need_id_is_searched_under_its_own_id():
    needs = ro.retrieval_needs({"retrieval_needs": [
        {"need_id": "a", "query": "sit to stand"}, {"need_id": "a", "query": "stair climbing"}]})
    assert [n["query"] for n in needs] == ["sit to stand", "stair climbing"]
    assert len({n["need_id"] for n in needs}) == 2 and needs[0]["need_id"] == "a"


def test_needs_beyond_the_bound_are_named_to_the_doctor():
    from app.features.plan_generation.application.review_localization import finding_detail

    assessment = {"retrieval_needs": _rows(ro.MAX_RETRIEVAL_NEEDS + 2)}
    assert len(ro.retrieval_needs(assessment)) == ro.MAX_RETRIEVAL_NEEDS
    [finding] = ro.retrieval_needs_not_searched_findings(assessment)
    assert finding["kind"] == ro.REGISTRY_NEEDS_NOT_SEARCHED and finding["outcome"] == "PROCEED"
    assert sorted(s["text"] for s in finding["subjects"].values()) == ["need 24", "need 25"]
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(finding, language), language
    assert ro.retrieval_needs_not_searched_findings({"retrieval_needs": _rows(3)}) == []


def test_through_the_pipeline_a_reused_need_id_is_searched(hooks):
    """Call 1's schema bounds the list (maxItems 24, enforced: an assessment with 25
    needs is refused as missing_required_fields), so the reachable drop was the reused id."""
    import asyncio

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    searched: list[list[str]] = []

    class Repo(BenchExerciseRepo):
        async def registry_by_need(self, *, needs, plan_language, top_k, condition_keywords=()):
            searched.append([n["need_id"] for n in needs])
            return await super().registry_by_need(needs=needs, plan_language=plan_language, top_k=top_k,
                                                  condition_keywords=condition_keywords)

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        first = (value.get("retrieval_needs") or [{"need_id": "n1", "query": "sit to stand", "origin_ids": []}])[0]
        value["retrieval_needs"] = [first, {**first, "query": "stair climbing"}]
        return value

    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": assess}), evidence_retriever=BenchEvidence(),
        exercise_repo=Repo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]))
    assert searched and len(searched[0]) == 2 and len(set(searched[0])) == 2, searched


from tests.unit.test_candidate_three_stage_pipeline import hooks  # noqa: E402,F401 (fixture)
