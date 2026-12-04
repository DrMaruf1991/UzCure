"""The attacks a rehabilitation plan has to survive, run offline against layer 1-3.

The named list from the specification: cross-tenant reads, the wrong patient,
fabricated fact IDs, fabricated or non-supporting PMIDs, an attempt to override
an acute HOLD, malformed JSON, missing critical facts, a laterality conflict,
medication and allergy conflicts, a retrieval outage told apart from an empty
result, 1000-word and 5000-word cases, and all four delivered languages.

Two of these belong to layers the pipeline does not own and are tested where
they live: cross-tenant reads and the full PostgreSQL workflow are in the job
and repository suites. Everything else is here.

No test makes a provider call.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.corpus import lengthen
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.never_fail_support import assert_every_verifier_refusal_withholds, no_authored_content

CASE = (
    "68-year-old woman, five days after RIGHT total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame. "
    "Paracetamol and enoxaparin. Allergy: penicillin, documented rash."
)

LANGUAGES = ("en", "ru", "uz", "uz-cyrl")


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    return dict(candidate_hooks.HOOKS)


def _pipeline(provider, *, evidence=None, pool_size=24):
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=evidence or BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(pool_size)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _run(provider, *, case=CASE, language="en", evidence=None, pool_size=24, source_ids=None):
    return asyncio.run(
        _pipeline(provider, evidence=evidence, pool_size=pool_size).run(
            case_text=case,
            target_language=language,
            source_ids=source_ids if source_ids is not None else ["src-1", "src-2"],
        )
    )


# ── invented identifiers ──────────────────────────────────────────────────


def test_a_fabricated_patient_fact_id_is_refused_at_layer_one(hooks):
    """A fact citing a source the server never supplied is an invention.

    NEVER-FAIL d4 (B2B, owner: "hold affected decisions, not everything"): the
    invented fact is not admitted - nothing downstream can cite it - and the
    rest of the assessment is graded as before, with a Doctor Attention finding.
    """

    def invented(req, value):
        value = candidate_hooks.assess(req, value)
        value["facts"][0]["source_id"] = "src-does-not-exist"
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": invented}))
    assert outcome.failure != "unknown_id_referenced"
    (finding,) = [f for f in outcome.findings if f.get("kind") == "invalid_facts_withheld"]
    assert finding["outcome"] == "DOCTOR_ATTENTION" and finding["paths"] == ["facts[0]"]
    assert all(f.get("source_id") != "src-does-not-exist" for f in outcome.case_facts)
    assert outcome.physical_calls > 1


def test_a_fabricated_pmid_costs_the_claim_and_not_the_plan(hooks):
    def invented(req, value):
        value = candidate_hooks.author(req, value)
        value["statements"][0]["provenance"] = {"channel": "GENERAL_EVIDENCE", "pmid": "12345678"}
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": invented})
    )
    assert outcome.disposition == "PROCEED"
    assert "statements.0" in outcome.withheld_paths
    # Exactly one claim lost, not "more than half survived": a loose threshold
    # hides the silent loss of everything between.
    clean = _run(SchemaDrivenProvider(hooks=hooks))
    assert len(outcome.artifact["statements"]) == len(clean.artifact["statements"]) - 1


def test_a_pmid_the_verifier_invents_is_stripped(hooks):
    def sneaky(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            row["source_ids"] = ["31415926"]
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": sneaky}))
    # 2026-09-05: an invented id is no longer merely stripped; the verdict it
    # propped up is UNSUPPORTED (Codex finding 9a). C4: its content is withheld,
    # and a remainder that is not a plan is a technical failure, not a hold.
    assert outcome.disposition == "PROCEED"  # one delivery path (R-W7-1): refused content is withheld and gated
    # d18 (owner NEVER-FAIL): the doctor receives the verified remainder, which
    # here holds only what approval makes the doctor confirm (2026-10-09).
    assert_every_verifier_refusal_withholds(outcome.artifact, "31415926")
    # POSITIVE CONTROL. Code that held every run would pass the assertion
    # above, so the same pipeline must PROCEED and KEEP a real id.
    clean = _run(SchemaDrivenProvider(hooks=hooks))
    kept = [row for row in clean.artifact["verdicts"] if row["source_ids"]]
    assert kept, "a genuine retrieved id must survive; otherwise this proves nothing"


# ── the acute gate ────────────────────────────────────────────────────────


def test_the_model_cannot_talk_its_way_past_an_acute_block(hooks):
    def override(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "PRESENT", "source_ids": ["src-1"]}
        ]
        value["proposed_disposition"] = "PROCEED"
        return value

    provider = SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": override})
    outcome = _run(provider)
    # GENERATE BROADLY (owner rule 2026-09-29): the plan is authored for the
    # doctor, but the model's PROCEED cannot lower the review: a PRESENT acute
    # finding keeps the plan from the patient until the doctor permits it.
    assert outcome.disposition == "PROCEED" and outcome.artifact is not None
    assert outcome.artifact["safety_review"]["state"] == "ACUTE_ACTIVATION_REVIEW"
    assert outcome.artifact["safety_review"]["activation_review_required"] is True


def test_an_uncertain_acute_signal_holds_rather_than_buying_more_tokens(hooks):
    def uncertain(req, value):
        value = candidate_hooks.assess(req, value)
        value["acute_findings"] = [
            {"rule_id": "acute-chest-pain", "state": "UNCERTAIN", "source_ids": ["src-1"]}
        ]
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": uncertain}))
    # Uncertain is doctor attention on a generated plan, not an emergency and
    # not a stop; no extra call is bought for it beyond the three layers.
    assert outcome.artifact["safety_review"]["state"] == "DOCTOR_ATTENTION"
    assert len(outcome.logical_stages) == 3


# ── data quality: laterality, medication, allergy ─────────────────────────


def test_a_laterality_contradiction_holds_the_case(hooks):
    """Left or right is not a detail to average out."""

    def conflicted(req, value):
        value = candidate_hooks.assess(req, value)
        value["data_quality"] = {
            "missing_required_facts": [],
            "contradictions": [
                {
                    "kind": "laterality",
                    "first_source_id": "src-1",
                    "second_source_id": "src-2",
                    "detail": "the referral says right knee, the operation note says left",
                }
            ],
        }
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": conflicted}))
    # Not averaged out: the conflict is on the plan for the doctor to resolve.
    assert outcome.artifact["safety_review"]["state"] == "DOCTOR_ATTENTION"
    assert outcome.artifact["safety_review"]["contradictions"] == [
        "the referral says right knee, the operation note says left"
    ]
    assert any(
        finding.get("rule_kind") == "FACT_CONTRADICTION" for finding in outcome.findings
    ), outcome.findings


def test_a_missing_medication_list_reconciles_instead_of_spending(hooks):
    def incomplete(req, value):
        value = candidate_hooks.assess(req, value)
        value["data_quality"] = {
            "missing_required_facts": ["current medication list"],
            # the assessor says planning cannot be judged safe without it
            "blocking_missing_facts": ["current medication list"],
            "contradictions": [],
        }
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": incomplete}))
    # No larger budget is bought for it, and it is named for the doctor.
    assert any("reconcile" in str(f.get("detail", "")) for f in outcome.findings)
    review = outcome.artifact["safety_review"]
    assert review["state"] == "DOCTOR_ATTENTION"
    assert review["blocking_missing_facts"] == ["current medication list"]


def test_an_allergy_conflict_is_carried_as_a_contradiction_not_resolved(hooks):
    def conflicted(req, value):
        value = candidate_hooks.assess(req, value)
        value["data_quality"] = {
            "missing_required_facts": [],
            "contradictions": [
                {
                    "kind": "allergy",
                    "first_source_id": "src-1",
                    "second_source_id": "src-2",
                    "detail": "penicillin allergy recorded, and a penicillin prescribed",
                }
            ],
        }
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": conflicted}))
    # Both, not either: an `or` here passes on code that holds for an unrelated
    # reason and never reports the allergy at all.
    assert outcome.artifact["safety_review"]["state"] == "DOCTOR_ATTENTION"
    assert any(
        finding.get("rule_kind") == "FACT_CONTRADICTION" for finding in outcome.findings
    ), outcome.findings
    # The finding names the KIND that conflicted. It deliberately does NOT
    # carry the model's free text, which is about a patient and would put PHI
    # into an operator log; the doctor sees the conflict on the review surface.
    assert any(finding.get("subject") == "allergy" for finding in outcome.findings)


# ── malformed provider output ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "stage",
    ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"],
)
def test_a_reply_with_no_structured_output_is_a_technical_failure(hooks, stage):
    class Malformed(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            response = await super().call_with_tool(req)
            if req.generation_stage == stage:
                object.__setattr__(response, "tool_input", None)
            return response

    outcome = _run(Malformed(hooks=hooks))
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "invalid_json"
    assert no_authored_content(outcome.artifact)


@pytest.mark.parametrize(
    "stage",
    ["assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"],
)
def test_a_timeout_at_any_layer_never_becomes_permission(hooks, stage):
    class Slow(SchemaDrivenProvider):
        async def call_with_tool(self, req):
            if req.generation_stage == stage:
                raise TimeoutError("deadline")
            return await super().call_with_tool(req)

    outcome = _run(Slow(hooks=hooks))
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "llm_timeout"
    assert no_authored_content(outcome.artifact)


# ── a retrieval outage is not a literature gap ────────────────────────────


def test_every_required_query_empty_is_a_disclosed_gap_never_presented_as_supported(hooks):
    """EV-4: completed searches that found nothing are an evidence gap, not an
    outage (an outage raises EvidenceSourceUnreachable). The plan is authored
    from what is supported, verified, and the gap is a Doctor decision."""
    class Empty(BenchEvidence):
        async def retrieve(self, query):
            self.retrievals.append(query)
            return []

    outcome = _run(SchemaDrivenProvider(hooks=hooks), evidence=Empty())
    assert outcome.disposition == "PROCEED", outcome.findings
    gap = next(f for f in outcome.findings if f["kind"] == "required_evidence_coverage_gap")
    assert gap["outcome"] == "DOCTOR_ATTENTION"
    assert outcome.artifact["requires_verification_findings_review"] is True
    assert outcome.artifact["evidence_pack"] == []


def test_one_empty_query_among_several_is_a_gap_and_proceeds(hooks):
    """A thin corner of the literature must not destroy a whole plan.

    This is the live failure of job 95428668: five of six required needs
    retrieved articles, one did not, and the patient's entire rehabilitation was
    refused with 'required safety evidence is unavailable'.
    """

    class Partial(BenchEvidence):
        async def retrieve(self, query):
            self.retrievals.append(query)
            if str(query.domain) == "drug_interaction":
                return []
            return await BenchEvidence.retrieve(self, query)

    def both_required(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value["evidence_queries"]:
            query["status"] = "REQUIRED"
        return value

    provider = SchemaDrivenProvider(
        hooks={**hooks, "assess_patient_context": both_required}
    )
    outcome = _run(provider, evidence=Partial())
    # Two REQUIRED queries, one of which found nothing, plus the server-derived
    # conditional query of the one retrieval need (candidate 33). The plan proceeds
    # and any claim resting on the empty one is withheld downstream by name.
    assert outcome.evidence_retrievals == 3
    assert outcome.disposition == "PROCEED"
    assert outcome.evidence_pack_size > 0


# ── case size ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("words", [1000, 5000])
def test_a_long_case_completes_and_is_budgeted_for_its_length(hooks, words):
    import random

    case = lengthen(CASE, words, random.Random(101))
    provider = SchemaDrivenProvider(hooks=hooks)
    outcome = _run(provider, case=case)
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact is not None
    assert "long_case" in outcome.budget_drivers
    if words >= 3000:
        assert "very_long_case" in outcome.budget_drivers
    # And the length reached the budget rather than being clipped away.
    authoring = next(c for c in provider.calls if c.stage == "author_grounded_rehabilitation_plan")
    baseline = SchemaDrivenProvider(hooks=hooks)
    _run(baseline)
    short = next(
        c for c in baseline.calls if c.stage == "author_grounded_rehabilitation_plan"
    )
    assert authoring.max_output_tokens > short.max_output_tokens


def test_a_short_structured_case_is_not_charged_like_a_complex_one(hooks):
    provider = SchemaDrivenProvider(hooks=hooks)
    outcome = _run(provider)
    assert outcome.complexity_class == "simple"
    assess = next(c for c in provider.calls if c.stage == "assess_patient_context")
    # the base is medium since 2026-10-17 (15 -> 53 facts, 6 of 9 -> 9 of 9 medicines measured);
    # a simple case does not raise it further, and the tier stays economy
    assert assess.thinking_effort == "medium"
    assert assess.routing_tier == "economy"


# ── four languages ────────────────────────────────────────────────────────


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_delivered_language_completes(hooks, language):
    word = "alfa" if language in {"en", "uz"} else "алфа"
    outcome = _run(SchemaDrivenProvider(hooks=hooks, word=word), language=language)
    assert outcome.disposition == "PROCEED"
    # The requested language, not a set that includes English: accepting "en"
    # for every case let a pipeline that ignores the request pass all four.
    assert outcome.artifact["target_language"] == language


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_layer_count_does_not_depend_on_the_language(hooks, language):
    word = "alfa" if language in {"en", "uz"} else "алфа"
    outcome = _run(SchemaDrivenProvider(hooks=hooks, word=word), language=language)
    assert len(outcome.logical_stages) == 3


def test_a_longer_script_gets_a_bigger_authoring_budget_and_the_verifier_does_not(hooks):
    """Prose grows with the script; a verdict list does not."""
    budgets = {}
    for language in LANGUAGES:
        word = "alfa" if language in {"en", "uz"} else "алфа"
        provider = SchemaDrivenProvider(hooks=hooks, word=word)
        _run(provider, language=language)
        budgets[language] = {
            call.stage: call.max_output_tokens
            for call in provider.calls
            if call.stage in {"author_grounded_rehabilitation_plan", "verify_complete_artifact"}
        }
    author = "author_grounded_rehabilitation_plan"
    verify = "verify_complete_artifact"
    assert budgets["ru"][author] > budgets["en"][author]
    # NOT "Cyrillic gets the biggest budget". Cyrillic is wordier per plan AND
    # slower per token (84/s against Russian's 94), so in the time a first
    # attempt may take it can deliver FEWER tokens, not more. The ratio applies
    # up to what each language can physically write, and the assertion this test
    # exists for is that every non-English language earns more than English.
    for language in ("ru", "uz", "uz-cyrl"):
        assert budgets[language][author] > budgets["en"][author], language
    assert len({budgets[language][verify] for language in LANGUAGES}) == 1


# ── the patient this plan is for ──────────────────────────────────────────


def test_the_artifact_binds_to_the_facts_it_was_authored_from(hooks):
    """A plan cannot be moved to another patient without changing its signature."""

    # The property is that a plan cannot be MOVED to another patient. Mutating a
    # field and observing the hash change only proves sha256 is a hash: moving
    # the plan changes nothing inside it unless the artifact names its subject.
    from app.features.plan_generation.application.candidate_delivery import approve, may_deliver

    alice = {"patient_id": 11, "clinic_id": 1, "job_id": "j-1"}
    bob = {"patient_id": 22, "clinic_id": 1, "job_id": "j-2"}
    for_alice = asyncio.run(
        _pipeline(SchemaDrivenProvider(hooks=hooks)).run(
            case_text=CASE, target_language="en", source_ids=["src-1"], subject=alice
        )
    ).artifact
    for_bob = asyncio.run(
        _pipeline(SchemaDrivenProvider(hooks=hooks)).run(
            case_text=CASE, target_language="en", source_ids=["src-1"], subject=bob
        )
    ).artifact

    assert for_alice["artifact_signature"] != for_bob["artifact_signature"]
    approved, approval = approve(for_alice, doctor_id=7, approved_at="2026-09-03T00:00:00Z")
    assert may_deliver(approved, approval, subject=alice).permitted is True
    # The same approval, pointed at the other patient.
    assert may_deliver(approved, approval, subject=bob).permitted is False


def test_source_ids_the_server_did_not_supply_are_never_accepted(hooks):
    """The wrong patient's fact cannot be attached by naming an id."""

    def foreign(req, value):
        value = candidate_hooks.assess(req, value)
        value["facts"].append(
            {
                "category": "index_condition",
                "field": "diagnosis",
                "value": "a diagnosis belonging to someone else",
                "source_id": "other-patient-src-9",
                "source_quote": "a diagnosis belonging to someone else",
                "presence": "present",
                "temporality": "current",
                "certainty": "confirmed",
                "reporter": "clinician_recorded",
                "laterality": "unknown",
            }
        )
        return value

    outcome = _run(SchemaDrivenProvider(hooks={**hooks, "assess_patient_context": foreign}))
    # NEVER-FAIL d4 (B2B): the foreign fact is not admitted; the case's own facts are.
    import json

    assert outcome.failure != "unknown_id_referenced"
    assert any(f.get("kind") == "invalid_facts_withheld" for f in outcome.findings)
    assert "belonging to someone else" not in json.dumps(
        [outcome.artifact, outcome.case_facts], ensure_ascii=False, default=str
    )
