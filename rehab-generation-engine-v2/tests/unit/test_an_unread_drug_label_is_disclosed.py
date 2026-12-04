"""SILENT-3 / SILENT-4: a regulatory drug label that was not read, or not read whole, is said so.

SILENT-3 root: a failed openFDA lookup (transport error, non-200 such as the
1,000/day key-less limit, or an adapter exception) was recorded only as an
audit row (`drug_label_lookup`, outcome `failed`; drug_label_source.py:162-176,
evidence_retriever.py:754-757) that no layer read: no finding, so the doctor
could not tell that a medication safety question was answered from the
literature alone. Drugs beyond a per-question bound (4) were not looked up at
all; that bound has since been removed (2026-10-11), and an old checkpoint's
`not_requested_over_bound` receipt is still disclosed.

SILENT-4 root: each label section was cut to 4,000 characters with no marker
(drug_label_source.py:123). The author and the verifier read the cut text as
the label's whole `drug_interactions` (or warnings) section, so an interaction
listed after the cut read as one the label does not list.

Zero network: every transport is a fake.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.infrastructure.drug_label_source import OpenFDADrugLabelSource
from tests.unit.test_candidate_three_stage_pipeline import hooks  # noqa: F401 (fixture)


def _record(text: str) -> dict:
    return {"set_id": "0b1c2d3e-0000-4000-8000-000000000009", "version": "3", "effective_time": "20250101",
            "drug_interactions": [text]}


def _source(answer_for):
    async def transport(url, params):
        answer = answer_for(params["search"])
        if isinstance(answer, Exception):
            raise answer
        return answer

    return OpenFDADrugLabelSource(transport)


def test_a_section_longer_than_the_bound_says_it_was_shortened():
    long_text = "7 DRUG INTERACTIONS " + ("word " * 1500) + "LATE-LISTED INTERACTION"
    source = _source(lambda search: (200, {"results": [_record(long_text)]}))
    [article] = asyncio.run(source.articles_for(["warfarin"]))
    assert "LATE-LISTED INTERACTION" not in article.passage
    assert "label section shortened" in article.passage and str(len(" ".join(long_text.split()))) in article.passage
    assert source.audit[-1]["sections_shortened"] == ["drug_interactions"]


def test_a_section_within_the_bound_is_whole_and_unmarked():
    source = _source(lambda search: (200, {"results": [_record("7 DRUG INTERACTIONS short.")]}))
    [article] = asyncio.run(source.articles_for(["warfarin"]))
    assert article.passage == "7 DRUG INTERACTIONS short."
    assert source.audit[-1].get("sections_shortened") == []


def test_every_named_medicine_is_looked_up_none_over_a_bound():
    """The per-question bound of 4 is gone (staging 092c21f0: amlodipine and
    furosemide, both on openFDA, were never requested). Every medicine the
    question names is asked for and has its own receipt."""
    asked: list[str] = []

    def answer(search):
        asked.append(search)
        return (404, None)

    source = _source(answer)
    asyncio.run(source.articles_for(["a", "b", "c", "d", "e", "f"]))
    assert len(asked) == 6
    assert [row["generic_name"] for row in source.audit] == ["a", "b", "c", "d", "e", "f"]
    assert not [row for row in source.audit if row.get("outcome") == "not_requested_over_bound"]


def test_an_unread_label_is_a_doctor_finding_in_four_languages():
    """An UNREADABLE label source (`failed`) is the medicine's explicit evidence
    GAP (owner order 2026-10-09; application/evidence_gaps): a Doctor Attention
    finding per question that names each medicine and must be decided before
    approval. Only the per-question bound (`not_requested_over_bound`) stays the
    `drug_label_not_read` disclosure. Both reach the doctor in four languages."""
    from app.features.plan_generation.application.candidate_runner import c4_findings
    from app.features.plan_generation.application.evidence_gaps import (
        EXTERNAL_EVIDENCE_GAP,
        evidence_gaps,
        gap_findings,
    )
    from app.features.plan_generation.application.review_localization import finding_detail
    from app.features.plan_generation.application.safety_domains import label_lookup_findings

    audit = [
        {"kind": "drug_label_lookup", "outcome": "failed", "generic_name": "warfarin", "query_id": "q1"},
        {"kind": "drug_label_lookup", "outcome": "returned", "generic_name": "metformin", "query_id": "q1"},
        {"kind": "drug_label_lookup", "outcome": "empty", "generic_name": "herbal tea", "query_id": "q1"},
        {"kind": "drug_label_lookup", "outcome": "not_requested_over_bound", "generic_name": "e",
         "query_id": "q2"},
        # The adapter itself raised: the question's drugs are the subject.
        {"kind": "drug_label_lookup", "outcome": "failed", "query_id": "q3",
         "query": {"drugs": ["apixaban"], "safety_domain": "interactions"}},
        {"kind": "pubmed_search", "outcome": "failed"},
    ]
    # The bound: a disclosure naming only the medicine never looked up.
    findings = label_lookup_findings(audit)
    assert [f["kind"] for f in findings] == ["drug_label_not_read"]
    finding = findings[0]
    assert finding["outcome"] == "PROCEED"
    assert sorted(s["text"] for s in finding["subjects"].values()) == ["e"]
    assert label_lookup_findings([audit[1], audit[2]]) == []
    for language in ("en", "ru", "uz", "uz-cyrl"):
        assert finding_detail(finding, language), language

    # The unreadable label: one gap per question, recorded as a failed read of
    # the openFDA label (never an empty answer), keeping its question id. A
    # returned label and an `empty` one (no label exists) are answers, not gaps.
    gaps = evidence_gaps(audit)
    assert [(g["query_id"], g["source"], g["reason"], g["scope"], g["affected_items"]) for g in gaps] == [
        ("q1", "openfda_drug_label", "source_unavailable", "label", ["warfarin"]),
        ("q3", "openfda_drug_label", "source_unavailable", "label", ["apixaban"]),
    ]
    assert all(g["clinician_verification_required"] for g in gaps)
    assert next(g for g in gaps if g["query_id"] == "q3")["domain"] == "interactions"
    assert evidence_gaps([audit[1], audit[2]]) == []

    # What the doctor sees: each anticoagulant BY NAME, as a decision required
    # before approval, in every review language.
    for language in ("en", "ru", "uz", "uz-cyrl"):
        rows = c4_findings(gap_findings(gaps), language)
        assert [(r.code, r.outcome) for r in rows] == [("EXTERNAL_EVIDENCE_GAP", "DOCTOR_ATTENTION")] * 2
        assert sorted(r.subject for r in rows) == ["apixaban", "warfarin"]
        for row in rows:
            assert row.detail and "openFDA" in row.detail, (language, row.detail)
        assert all(f["kind"] == EXTERNAL_EVIDENCE_GAP for f in gap_findings(gaps))


def test_the_pipeline_raises_the_label_finding_from_the_evidence_audit(hooks):  # noqa: F811 - pytest fixture
    """Driven through the real three-call pipeline: the evidence adapter's audit
    names a failed label lookup, and the delivered outcome carries the medicine's
    explicit gap - by name, approval-gated, on the signed artifact and the
    delivered plan, and told to Calls 2 and 3."""
    import asyncio
    import json

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    class Evidence(BenchEvidence):
        @property
        def query_audit(self):
            return [{"kind": "drug_label_lookup", "outcome": "failed", "generic_name": "enoxaparin",
                     "query_id": "q1"}]

    told: dict[str, list[dict]] = {}

    def telling(stage):
        def hook(req, value):
            told.setdefault(stage, []).append(json.loads(req.user_message))
            return hooks[stage](req, value) if stage in hooks else value
        return hook

    stages = ("author_grounded_rehabilitation_plan", "verify_complete_artifact")
    provider = SchemaDrivenProvider(hooks={**hooks, **{stage: telling(stage) for stage in stages}})
    pipeline = CandidatePipeline(
        llm=provider, evidence_retriever=Evidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]))
    assert outcome.disposition == "PROCEED" and len(provider.calls) == 3
    # The unreadable label is a gap, not the bound's disclosure.
    assert not [f for f in outcome.findings if f.get("kind") == "drug_label_not_read"]
    found = [f for f in outcome.findings if f.get("kind") == "external_evidence_gap"]
    assert len(found) == 1 and found[0]["outcome"] == "DOCTOR_ATTENTION"
    assert [s["text"] for s in found[0]["subjects"].values()] == ["enoxaparin"]
    [gap] = outcome.artifact["evidence_gaps"]
    assert (gap["source"], gap["reason"], gap["query_id"], gap["affected_items"]) == (
        "openfda_drug_label", "source_unavailable", "q1", ["enoxaparin"])
    assert outcome.artifact["requires_verification_findings_review"] is True
    # Calls 2 and 3 are told which evidence is missing, inside the same three calls.
    from app.features.plan_generation.application.evidence_gaps import model_view

    [missing] = model_view([gap])
    assert [body.get("evidence_gaps") for body in told["author_grounded_rehabilitation_plan"]] == [[missing]]
    assert [body["shared_context"].get("evidence_gaps") for body in told["verify_complete_artifact"]] == [[missing]]
    plan = to_generation_outcome(outcome, "ru").plan
    [delivered] = plan.evidence_gaps
    assert delivered.gap_id == gap["gap_id"] and delivered.finding_code == "EXTERNAL_EVIDENCE_GAP"
    [row] = [f for f in plan.findings if f.finding_id == delivered.finding_id]
    assert row.subject == "enoxaparin" and row.outcome == "DOCTOR_ATTENTION" and row.detail
    assert "enoxaparin" in json.dumps(outcome.artifact["evidence_gaps"])


def test_a_pubmed_abstract_longer_than_the_bound_says_it_was_shortened():
    from app.services.rehab.pubmed_service import _ABSTRACT_MAX_CHARS, _abstracts_with_truncation

    body = "Results " + ("data " * 1200) + "LATE RESULT"
    xml = ("<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>42</PMID><Article><Abstract>"
           f"<AbstractText>{body}</AbstractText></Abstract></Article></MedlineCitation></PubmedArticle>"
           "</PubmedArticleSet>")
    out, truncated = _abstracts_with_truncation(xml)
    assert truncated == ["42"] and "LATE RESULT" not in out["42"]
    assert f"abstract shortened: the first {_ABSTRACT_MAX_CHARS} of" in out["42"]


def test_a_fetched_label_excluded_from_the_pack_is_a_distinct_review_gap(hooks):  # noqa: F811 - pytest fixture
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import CASE

    label = "fdalabel:fixture-insulin:v1:warnings_and_cautions"

    class Evidence(BenchEvidence):
        @property
        def query_audit(self):
            return [
                {"kind": "drug_label_lookup", "source": "openfda_drug_label",
                 "outcome": "returned", "generic_name": "insulin glargine", "query_id": "q1"},
                {"kind": "drug_label_question_coverage", "source": "openfda_drug_label",
                 "generic_name": "insulin glargine", "query_id": "q1", "lookup_outcome": "returned",
                 "requested_sections": ["warnings_and_cautions"],
                 "retrieved_evidence_ids": [label], "evidence_ids": [label]},
            ]

    pipeline = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks=hooks), evidence_retriever=Evidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"]))
    assert not any(f.get("kind") == "drug_label_not_read" for f in outcome.findings)
    gaps = [f for f in outcome.findings if f.get("kind") == "drug_label_not_in_evidence_pack"]
    assert len(gaps) == 1 and gaps[0]["outcome"] == "DOCTOR_ATTENTION"
    assert list(gaps[0]["subjects"].values()) == [{"text": "insulin glargine", "source": "evidence"}]
    assert outcome.artifact["drug_label_coverage"][0]["outcome"] == "not_in_evidence_pack"
    assert outcome.artifact["requires_verification_findings_review"] is True
