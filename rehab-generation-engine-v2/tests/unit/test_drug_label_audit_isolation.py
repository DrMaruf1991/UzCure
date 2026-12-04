"""Overlapping label questions must not share audit receipts or false failures.

Injected transport only: these regression fixtures never contact a provider.
"""

import asyncio
from dataclasses import replace

import pytest

from app.features.plan_generation.application.ports import EvidenceQuery
from app.features.plan_generation.application.safety_domains import (
    label_coverage_findings, label_evidence_coverage, label_lookup_findings,
)
from app.features.plan_generation.infrastructure.drug_label_source import OpenFDADrugLabelSource
from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever


def _fixture():
    calls = []

    async def transport(url, params):
        name = params["search"].split('"')[1]
        calls.append(name)
        await asyncio.sleep(0)  # force overlapping dispatches, without a clock delay
        return 200, {"results": [{
            "set_id": "fixture-" + name, "version": "1", "effective_time": "20261006",
            "warnings_and_cautions": ["Fixture warnings."],
            "drug_interactions": ["Fixture interactions."],
        }]}

    source = OpenFDADrugLabelSource(transport)
    return PubMedEvidenceRetriever(label_source=source), source, calls


def _query(query_id, drugs, domain="medication_precautions"):
    return EvidenceQuery(condition="fixture", query_id=query_id, drugs=tuple(drugs), safety_domain=domain)


def test_overlapping_questions_have_only_their_own_lookup_receipts():
    async def scenario():
        retriever, source, calls = _fixture()
        small = _query("one", ["metformin"])
        large = _query("five", ["aspirin", "atorvastatin", "losartan", "amlodipine", "metformin"])
        returned = await asyncio.gather(retriever._label_articles(small), retriever._label_articles(large))
        rows = [r for r in retriever.query_audit if r.get("kind") == "drug_label_lookup"]
        assert [r["generic_name"] for r in rows if r["query_id"] == "one"] == ["metformin"]
        assert sum(bool(r.get("physical_request")) for r in rows) == len(calls) == 5
        assert len(source.audit) == 5  # five dispatches; no medicine left unrequested
        assert returned[0][0].pmid.startswith("fdalabel:fixture-metformin:")
        assert label_lookup_findings(rows) == []  # fetched by the other question

    asyncio.run(scenario())


def test_success_reconciles_another_question_failure_case_insensitively_by_source():
    rows = [
        {"kind": "drug_label_lookup", "source": "openfda_drug_label", "generic_name": " Metformin ",
         "query_id": "q1", "outcome": "not_requested_over_bound"},
        {"kind": "drug_label_lookup", "source": "openfda_drug_label", "generic_name": "metformin",
         "query_id": "q2", "outcome": "returned", "sections": ["warnings_and_cautions"]},
    ]
    assert label_lookup_findings(rows) == []
    rows[1]["source"] = "different_regulatory_source"
    assert label_lookup_findings(rows)  # success at another source is not this receipt


def test_same_question_in_flight_dispatches_once_but_keeps_both_query_receipts():
    async def scenario():
        retriever, _, calls = _fixture()
        a = _query("precautions", ["metformin"])
        b = _query("interactions", ["metformin"], "interactions")
        first, second = await asyncio.gather(retriever._label_articles(a), retriever._label_articles(b))
        assert calls == ["metformin"]
        assert first[0].pmid.endswith(":warnings_and_cautions")
        assert second[0].pmid.endswith(":drug_interactions")
        rows = [r for r in retriever.query_audit if r.get("kind") == "drug_label_lookup"]
        assert {r["query_id"] for r in rows} == {"precautions", "interactions"}
        assert sum(bool(r.get("physical_request")) for r in rows) == 1

    asyncio.run(scenario())


def test_question_order_does_not_decide_which_medicines_are_read():
    """Under the old bound of 4 the question's ORDER chose which medicine went
    unread. Every named medicine is read, each once across questions."""
    async def scenario():
        retriever, _, calls = _fixture()
        first = await retriever._label_articles(_query("first", ["a", "b", "c", "d", "e"]))
        reordered = await retriever._label_articles(_query("reordered", ["e", "b", "c", "d", "a"]))
        for selected in (first, reordered):
            assert {a.pmid.split(":")[1] for a in selected} == {f"fixture-{n}" for n in "abcde"}
        assert sorted(calls) == ["a", "b", "c", "d", "e"]  # memo: one request per medicine

    asyncio.run(scenario())


def test_fetched_excluded_and_included_are_distinct_for_each_question_and_drug():
    async def scenario():
        retriever, _, calls = _fixture()
        query = _query("diabetes", ["metformin", "insulin glargine", "insulin lispro"])
        answer = await retriever._label_articles(query)
        pack = [a for a in answer if "fixture-metformin:" in a.pmid]
        coverage = label_evidence_coverage(retriever.query_audit, pack)
        by_name = {r["generic_name"]: r for r in coverage}
        assert len(calls) == 3 and len(coverage) == 3
        assert by_name["metformin"]["outcome"] == "included"
        for drug in ("insulin glargine", "insulin lispro"):
            assert by_name[drug]["lookup_outcomes"] == ["returned"]
            assert by_name[drug]["outcome"] == "not_in_evidence_pack"
            assert by_name[drug]["excluded_evidence_ids"]
            assert by_name[drug]["included_evidence_ids"] == []
        assert label_lookup_findings(retriever.query_audit) == []
        findings = label_coverage_findings(coverage)
        assert [f["kind"] for f in findings] == ["drug_label_not_in_evidence_pack"]
        assert {s["text"] for s in findings[0]["subjects"].values()} == {"insulin glargine", "insulin lispro"}
        assert label_coverage_findings(label_evidence_coverage(retriever.query_audit, answer)) == []
        # Stable paths do not depend on concurrent completion/audit order.
        assert coverage == label_evidence_coverage(list(reversed(retriever.query_audit)), pack)

    asyncio.run(scenario())


def test_fetched_label_without_requested_sections_is_not_a_fetch_failure():
    async def scenario():
        async def transport(url, params):
            return 200, {"results": [{"set_id": "fixture", "version": "1",
                                       "drug_interactions": ["Fixture interaction."]}]}
        retriever = PubMedEvidenceRetriever(label_source=OpenFDADrugLabelSource(transport))
        answer = await retriever._label_articles(_query("precautions", ["metformin"]))
        assert answer == []
        coverage = label_evidence_coverage(retriever.query_audit, answer)
        assert coverage[0]["outcome"] == "no_relevant_sections"
        assert coverage[0]["retrieved_evidence_ids"] == ["fdalabel:fixture:v1:drug_interactions"]
        assert label_lookup_findings(retriever.query_audit) == []
        findings = label_coverage_findings(coverage)
        assert [f["kind"] for f in findings] == ["drug_label_section_unavailable"]
        from app.features.plan_generation.application.review_localization import finding_detail
        for lang in ("en", "ru", "uz", "uz-cyrl"):
            assert finding_detail(findings[0], lang)

    asyncio.run(scenario())


def test_pack_exclusion_finding_is_localized_and_empty_old_receipts_remain_unknown():
    from app.features.plan_generation.application.review_localization import finding_detail

    assert label_evidence_coverage([{"kind": "drug_label_lookup", "outcome": "returned"}], []) == []
    finding = {"kind": "drug_label_not_in_evidence_pack"}
    for lang in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(finding, lang)


def test_the_fifth_medicine_of_a_question_is_read_and_covered_for_that_question():
    """The 5th medicine was `not_requested_over_bound` for its question even
    when another question had fetched it. Now it is read for both questions,
    from one shared request, and each question's coverage is its own."""
    async def scenario():
        retriever, _, calls = _fixture()
        small = _query("one", ["metformin"])
        five = _query("five", ["a", "b", "c", "d", "metformin"])
        a, b = await asyncio.gather(retriever._label_articles(small), retriever._label_articles(five))
        coverage = label_evidence_coverage(retriever.query_audit, a + b)
        target = next(r for r in coverage if r["query_id"] == "five" and r["generic_name"] == "metformin")
        assert target["outcome"] == "included"
        assert target["retrieved_evidence_ids"]
        assert label_lookup_findings(retriever.query_audit) == []
        assert len(calls) == 5

    asyncio.run(scenario())


def test_cancellation_records_attempted_dispatches_and_does_not_cache_an_answer():
    async def scenario():
        entered = asyncio.Event()
        calls = []

        async def transport(url, params):
            name = params["search"].split('"')[1]
            calls.append(name)
            if name == "b" and calls.count("b") == 1:
                entered.set()
                await asyncio.Event().wait()
            return 200, {"results": [{"set_id": "fixture-" + name, "version": "1",
                                       "warnings_and_cautions": ["Fixture."]}]}

        retriever = PubMedEvidenceRetriever(label_source=OpenFDADrugLabelSource(transport))
        query = _query("cancelled", ["a", "b"])
        task = asyncio.create_task(retriever._label_articles(query))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        rows = [r for r in retriever.query_audit if r.get("kind") == "drug_label_lookup"]
        assert [r["outcome"] for r in rows] == ["returned", "cancelled"]
        assert len({r["dispatch_id"] for r in rows}) == 2
        answer = await retriever._label_articles(replace(query, query_id="retry"))
        assert len(answer) == 2
        # The cancelled medicine is not cached and is asked again; the one whose
        # label was read in full is not re-requested (one request per medicine).
        assert calls == ["a", "b", "b"]

    asyncio.run(scenario())
