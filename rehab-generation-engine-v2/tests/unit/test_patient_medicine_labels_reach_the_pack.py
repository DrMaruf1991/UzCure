"""A patient's own medicine label, once read, reaches the author AND the verifier.

Reproduced on staging (engine 8cdc1a6, the four live cases, 2026-10-10):

* every job had `not_requested_over_bound` lookups: a label question naming
  more than 4 medicines left the rest unread (092c21f0: amlodipine and
  furosemide; openFDA answers both, verified live from the staging container);
* label sections competed with PubMed abstracts in the 12-slot literature cap
  and were cut with `exclusion_reason=prompt_capacity` (092c21f0 precautions:
  8 retrieved, 2 included; 8b29f360 precautions: 9 retrieved, 1 included);
* the memo was keyed by each question's ordered medicine list: 35 openFDA
  requests for 21 distinct medicines across the four jobs (apixaban x3);
* the verifier read label rows only inside a 24k-char safety budget that five
  4,000-char sections fill;
* two label questions with the same condition and drugs collapsed into ONE
  search, so the second question's sections were never read, silently.

Each drop surfaced as a doctor-facing finding raised against the engine's own
limits (drug_label_not_read, drug_label_not_in_evidence_pack).

Invariant: every medicine a label question names is read once per job; every
section the question requires and the source returned is in the pack the author
reads and in the evidence the verifier reads. Only the source itself (not
found, failed, refused) may leave one out, and then it is disclosed.

Injected transports only: no provider is contacted.
"""

from __future__ import annotations

import asyncio

from app.features.plan_generation.application.pipeline.assessment import retrieval_group_key
from app.features.plan_generation.application.pipeline.sources import SourcesMixin
from app.features.plan_generation.application.pipeline.verification import VerificationMixin
from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.application.safety_domains import (
    label_coverage_findings,
    label_evidence_coverage,
    label_lookup_findings,
)
from app.features.plan_generation.infrastructure.drug_label_source import (
    OpenFDADrugLabelSource,
    is_label_evidence_id,
)
from app.features.plan_generation.infrastructure.evidence_retriever import (
    PubMedEvidenceRetriever,
    _MAX_EVIDENCE_FOR_PROMPT,
)

# The six medicines case 092c21f0's label questions named.
LABEL_DRUGS = ["warfarin", "enoxaparin", "tramadol", "donepezil", "amlodipine", "furosemide"]
LABEL_QUESTIONS = ("safety:interactions", "safety:medication_precautions", "safety:adverse_events")
# The 11 questions the staging job planned, in its order. Each question has its
# own condition text, so each is its own search, as on staging.
QUESTIONS = [
    ("safety:interactions", "interactions", LABEL_DRUGS),
    ("safety:medication_precautions", "medication_precautions", LABEL_DRUGS),
    ("safety:contraindications", "contraindications", []),
    ("safety:adverse_events", "adverse_events", LABEL_DRUGS),
    ("safety:red_flags_escalation", "red_flags_escalation", []),
    ("safety:stop_criteria", "stop_criteria", []),
    ("safety:monitoring", "monitoring", []),
    ("safety:progression_limits", "progression_limits", []),
    ("safety:return_to_activity", "return_to_activity", []),
    ("safety:diet", "diet", []),
    ("safety:supplements", "supplements", []),
]


def _transport(calls: list[str], *, missing: frozenset[str] = frozenset(), in_flight: list[int] | None = None):
    live = [0]

    async def transport(url, params):
        name = params["search"].split('"')[1]
        calls.append(name)
        live[0] += 1
        if in_flight is not None:
            in_flight.append(live[0])
        await asyncio.sleep(0)  # let siblings start, without a clock delay
        live[0] -= 1
        if name in missing:
            return 404, {"error": {"code": "NOT_FOUND"}}
        return 200, {"results": [{
            "set_id": f"set-{name}", "version": "1", "effective_time": "20261001",
            "drug_interactions": [f"{name} interactions."],
            "warnings_and_cautions": [f"{name} warnings."],
            "contraindications": [f"{name} contraindications."],
            "adverse_reactions": [f"{name} adverse reactions."],
        }]}

    return transport


def _retriever(calls: list[str], **kwargs) -> PubMedEvidenceRetriever:
    retriever = PubMedEvidenceRetriever(label_source=OpenFDADrugLabelSource(_transport(calls, **kwargs)))

    async def literature(query):  # ten ranked PubMed answers per question
        return [EvidenceArticle(pmid=f"{abs(hash(query.condition)) % 10**6:06d}{i:02d}", title="t",
                                journal="j", year="2025", url="https://example.invalid",
                                passage="p", retraction_status="pubmed_current")
                for i in range(10)]

    retriever._retrieve_for = literature
    return retriever


def _planned(condition_for=lambda domain: f"hip fracture hemiarthroplasty {domain}"):
    return [{"query_id": qid, "condition": condition_for(domain), "domain": domain,
             "safety_domain": domain, "drugs": drugs, "status": "REQUIRED"}
            for qid, domain, drugs in QUESTIONS]


async def _run(planned=None, **kwargs):
    calls: list[str] = []
    pipeline = SourcesMixin()
    pipeline._evidence = _retriever(calls, **kwargs)
    pack = await pipeline._retrieve(planned or _planned())
    audit = [*pipeline._evidence.query_audit, *pipeline._evidence_pack_audit]
    return pack, audit, calls


def _coverage(audit, pack):
    return {(row["query_id"], row["generic_name"]): row for row in label_evidence_coverage(audit, pack)}


def test_every_medicine_a_label_question_names_is_read():
    _, audit, calls = asyncio.run(_run())
    assert sorted(set(calls)) == sorted(LABEL_DRUGS)
    assert label_lookup_findings(audit) == [], "a medicine was left unread by the engine's own bound"


def test_each_medicine_label_is_requested_once_per_job():
    """Three label searches name the same six medicines: six requests, not 18."""
    _, audit, calls = asyncio.run(_run())
    searched = {row["query_id"] for row in audit if row.get("kind") == "drug_label_question_coverage"}
    assert searched == set(LABEL_QUESTIONS), "the memo is only exercised by three label searches"
    assert sorted(calls) == sorted(LABEL_DRUGS)
    physical = [r for r in audit if r.get("kind") == "drug_label_lookup" and r.get("physical_request")]
    assert sorted(r["generic_name"] for r in physical) == sorted(LABEL_DRUGS)


def test_every_read_label_section_each_question_needs_is_in_the_pack():
    pack, audit, _ = asyncio.run(_run())
    coverage = _coverage(audit, pack)
    assert {qid for qid, _ in coverage} == set(LABEL_QUESTIONS)
    for qid in LABEL_QUESTIONS:
        for drug in LABEL_DRUGS:
            assert coverage[(qid, drug)]["outcome"] == "included", (qid, drug, coverage[(qid, drug)]["outcome"])
    assert label_coverage_findings(label_evidence_coverage(audit, pack)) == []
    sections = {a.pmid.rsplit(":", 1)[-1] for a in pack if is_label_evidence_id(a.pmid)}
    assert {"drug_interactions", "warnings_and_cautions", "contraindications", "adverse_reactions"} <= sections


def test_literature_stays_within_its_cap():
    """The other direction: labels do not lift the bound on literature."""
    pack, _, _ = asyncio.run(_run())
    literature = [a for a in pack if not is_label_evidence_id(a.pmid)]
    assert len(literature) == _MAX_EVIDENCE_FOR_PROMPT
    # rank 1 of every question is still kept first
    assert {qid for qid, _, _ in QUESTIONS} <= {q for a in literature for q in a.query_ids}


def test_a_label_the_source_does_not_have_is_still_disclosed():
    """Only the source may leave a medicine out, and then it is said."""
    pack, audit, _ = asyncio.run(_run(missing=frozenset({"furosemide"})))
    for (qid, drug), row in _coverage(audit, pack).items():
        assert row["outcome"] == ("not_found" if drug == "furosemide" else "included"), (qid, drug)


def test_two_label_questions_with_the_same_condition_are_two_searches():
    """Same condition text and drugs, different label domain: the second
    question's sections were never read (one grouped search), silently."""
    planned = _planned(condition_for=lambda domain: "hip fracture hemiarthroplasty")
    assert len({retrieval_group_key(q) for q in planned if q["query_id"] in LABEL_QUESTIONS}) == 3
    non_label = [q for q in planned if q["query_id"] not in LABEL_QUESTIONS]
    assert len({retrieval_group_key(q) for q in non_label}) == 1, "non-label questions still group"
    pack, audit, calls = asyncio.run(_run(planned))
    assert {qid for qid, _ in _coverage(audit, pack)} == set(LABEL_QUESTIONS)
    assert sorted(calls) == sorted(LABEL_DRUGS)


def test_a_questions_medicines_are_read_concurrently():
    in_flight: list[int] = []
    asyncio.run(_run(in_flight=in_flight))
    assert max(in_flight) > 1, "medicines were read one by one inside the evidence window"


def test_the_verifier_reads_every_label_its_safety_questions_read():
    """Built directly (not from pack assembly) so it holds on any pack: 18 label
    sections near the 4,000-char bound, as staging packs have, plus literature."""
    big = "x" * 3_900
    labels = [EvidenceArticle(pmid=f"fdalabel:set-{drug}:v1:{section}", title="label", journal="FDA",
                              year="2026", url="https://example.invalid", passage=big,
                              source="openfda_drug_label", retraction_status="label_version",
                              query_ids=(qid,))
              for drug in LABEL_DRUGS
              for qid, section in (("safety:interactions", "drug_interactions"),
                                   ("safety:medication_precautions", "warnings_and_cautions"),
                                   ("safety:adverse_events", "adverse_reactions"))]
    literature = [EvidenceArticle(pmid=f"3{i:07d}", title="t", journal="j", year="2025",
                                  url="https://example.invalid", passage="p" * 1_500,
                                  retraction_status="pubmed_current", query_ids=("safety:monitoring",))
                  for i in range(6)]
    pack = labels + literature
    verifier = VerificationMixin.__new__(VerificationMixin)
    verifier._evidence_row = SourcesMixin._evidence_row
    kept, _ = verifier._verifier_evidence(pack, set(), safety_query_ids=[q for q, _, _ in QUESTIONS])
    labels_in_pack = {a.pmid for a in pack if is_label_evidence_id(a.pmid)}
    labels_sent = {row["pmid"] for row in kept if is_label_evidence_id(row["pmid"])}
    assert labels_sent == labels_in_pack, f"{len(labels_in_pack - labels_sent)} label rows withheld from the verifier"
    literature_sent = [row for row in kept if not is_label_evidence_id(row["pmid"])]
    assert literature_sent, "labels must not push the safety literature out of the verifier's budget"
