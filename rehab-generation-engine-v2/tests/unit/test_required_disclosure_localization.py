"""The captured Uzbek case's missing facts must not bypass author/verifier."""

import json
from copy import deepcopy

import pytest

from app.features.plan_generation.application.disclosure_localization import (
    PREFIX,
    absence_sentence,
    disclosure_claims,
    required_disclosures,
    verified_disclosures,
)

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run
from tests.never_fail_support import no_authored_content


def test_missing_disclosure_cannot_be_copied_directly_from_assessment(monkeypatch):
    # First of 14 English absences copied into live Uzbek job b55ab0db... .
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)

    def assess(req, value):
        result = candidate_hooks.assess(req, value)
        result["data_quality"]["missing_required_facts"] = ["Allergy history is not stated."]
        return result

    def author(req, value):
        result = candidate_hooks.author(req, value)
        result.pop("localized_disclosures", None)
        return result

    outcome, provider = run(
        {
            **candidate_hooks.HOOKS,
            "assess_patient_context": assess,
            "author_grounded_rehabilitation_plan": author,
        }
    )
    # Was: the run stopped (missing_required_fields). Which disclosures a job requires is
    # its identity (S8), so the wire admits an answer that omits them; contract
    # conformance (2026-10-12). The omitted localization is ONE disclosure: delivered as
    # the server's own source sentence, never the author's (absent) text, and the doctor
    # confirms it before approval.
    assert outcome.disposition == "PROCEED", (outcome.failure, outcome.findings[-2:])
    (row,) = [r for r in outcome.disclosure_provenance if r["source_kind"] == "assessment_missing_fact"]
    assert row["verification"] == "server_source_sentence" and row["text"] == row["source_text"]
    assert outcome.withheld_reasons[row["claim_path"]] == "admission:DISCLOSURE_NOT_LOCALIZED"
    assert any(f.get("kind") == "disclosure_awaiting_doctor" for f in outcome.findings)


def assessment(texts=None):
    return {
        "data_quality": {
            "missing_required_facts": texts or ["Allergy history is not stated."],
            "blocking_missing_facts": [],
        }
    }


def authored(source, text="Allergy history is not recorded."):
    return {
        "localized_disclosures": [
            {"disclosure_id": row["disclosure_id"], "text": text}
            for row in required_disclosures(source)
        ]
    }


def supported(claims):
    return [{"claim_path": row["claim_path"], "verdict": "SUPPORTED"} for row in claims]


def test_ids_bind_snapshot_and_keep_duplicate_sources_distinct():
    source = assessment(["Not stated.", "Not stated."])
    ids = required_disclosures(source)
    assert len({r["disclosure_id"] for r in ids}) == 2
    assert ids == required_disclosures(deepcopy(source))
    assert (
        ids[0]["disclosure_id"]
        != required_disclosures(assessment(["Negative.", "Not stated."]))[0]["disclosure_id"]
    )


@pytest.mark.parametrize("corruption", ["missing", "duplicate", "extra", "blank", "reserved"])
def test_sidecar_requires_exact_source_coverage(corruption):
    source = assessment()
    payload = authored(source)
    rows = payload["localized_disclosures"]
    if corruption == "missing":
        rows.clear()
    elif corruption == "duplicate":
        rows.append(dict(rows[0]))
    elif corruption == "extra":
        rows.append({"disclosure_id": "invented", "text": "Invented"})
    elif corruption == "blank":
        rows[0]["text"] = " "
    else:
        payload["statements"] = [{"claim_path": PREFIX + "forged"}]
    with pytest.raises(ValueError):
        disclosure_claims(source, payload)


@pytest.mark.parametrize(
    "language_text",
    [
        "Allergy history is not stated.",
        "Аллергологический анамнез не указан.",
        "Allergiya tarixi ko‘rsatilmagan.",
        "Аллергия тарихи кўрсатилмаган.",
    ],
)
def test_verified_text_and_original_source_have_separate_labeled_fields(language_text):
    source = assessment()
    claims = disclosure_claims(source, authored(source, language_text))
    result = verified_disclosures(source, claims, supported(claims))
    assert result[0]["text"] == language_text
    # The source is the server's complete absence sentence (a bare noun
    # phrase made the verifier read the translated predicate as an added
    # absence assertion, job a4925737); this fact already carries it.
    assert result[0]["source_text"] == absence_sentence(
        source["data_quality"]["missing_required_facts"][0]
    )
    assert result[0]["source_text"].endswith("not stated.")
    assert result[0]["source_kind"] == "assessment_missing_fact"
    assert result[0]["verification"] == "verified"


@pytest.mark.parametrize(
    "failure",
    [
        "missing_claim",
        "missing_verdict",
        "duplicate_verdict",
        "unsupported",
        "source_changed",
        "withheld",
    ],
)
def test_final_guard_cannot_prune_or_merge_required_disclosures(failure):
    source = assessment()
    claims = disclosure_claims(source, authored(source))
    checks, withheld = supported(claims), []
    if failure == "missing_claim":
        claims.clear()
    elif failure == "missing_verdict":
        checks.clear()
    elif failure == "duplicate_verdict":
        checks.append(dict(checks[0]))
    elif failure == "unsupported":
        checks[0]["verdict"] = "LANGUAGE_MEANING_ERROR"
    elif failure == "source_changed":
        claims[0]["disclosure_source"]["source_text"] = "No allergies."
    else:
        withheld = [claims[0]["claim_path"]]
    with pytest.raises(ValueError):
        verified_disclosures(source, claims, checks, withheld)


def resolved_wire_claims(payload):
    """The verifier's claims with each disclosure source read where the wire puts it.

    A localization claim names its source by disclosure_id; the complete
    immutable source travels once, in shared_context.required_disclosures.
    Every named source must be there in full, or the verifier could not judge
    the translation.
    """
    sources = {
        row["disclosure_id"]: row
        for row in payload["shared_context"]["required_disclosures"]
    }
    claims = []
    for claim in payload["claims"]:
        named = claim.get("disclosure_source")
        if named:
            source = named if "source_text" in named else sources[named["disclosure_id"]]
            assert source["disclosure_id"] == named["disclosure_id"] and source["source_text"]
            claim = {**claim, "disclosure_source": source}
        claims.append(claim)
    return claims


def localized_hooks(*, reject=False, omit=False, repair=False, duplicate=False):
    def assess(req, value):
        result = candidate_hooks.assess(req, value)
        result["data_quality"].update(
            assessment(["Allergy history is not stated.", "Current eGFR beyond 53 is not stated."])[
                "data_quality"
            ]
        )
        return result

    def author(req, value):
        result = candidate_hooks.author(req, value)
        sources = json.loads(req.user_message)["required_disclosures"]
        result["localized_disclosures"] = [
            {"disclosure_id": row["disclosure_id"], "text": row["source_text"]} for row in sources
        ]
        return result

    checks = []

    def verify(req, value):
        payload = json.loads(req.user_message)
        source_claims = [r for r in resolved_wire_claims(payload) if r.get("disclosure_source")]
        checks.extend(source_claims)
        result = candidate_hooks.verify(req, value)
        for row in result["verdicts"]:
            if row["claim_path"].startswith(PREFIX):
                claim = next(c for c in source_claims if c["claim_path"] == row["claim_path"])
                # The strict wire offers a localization claim no source to
                # choose; the server binds its own disclosure_id.
                row["source_ids"] = []
                if reject and claim["text"] != "Corrected complete translation":
                    row.update(
                        verdict="LANGUAGE_MEANING_ERROR",
                        repairable=repair,
                        reason_codes=["SOURCE_MEANING_CHANGED"],
                    )
        if omit:
            result["verdicts"] = [
                r for r in result["verdicts"] if not r["claim_path"].startswith(PREFIX)
            ]
        if duplicate:
            result["verdicts"].extend(
                deepcopy(r) for r in list(result["verdicts"]) if r["claim_path"].startswith(PREFIX)
            )
        return result

    def fix(req, value):
        result = candidate_hooks.repair(req, value)
        result["patches"] = [
            {
                "claim_path": row["claim_path"],
                "action": "REPLACE",
                "text": "Corrected complete translation",
                "preserved_reason_codes": [],
                "provenance": {"channel": "GENERAL_EVIDENCE", "pmid": "forged"},
            }
            for row in json.loads(req.user_message)["claims"]
        ]
        return result

    return {
        **candidate_hooks.HOOKS,
        "assess_patient_context": assess,
        "author_grounded_rehabilitation_plan": author,
        "verify_complete_artifact": verify,
        "repair_rejected_artifact_paths": fix,
    }, checks


def test_source_linked_disclosures_reach_verifier_and_final_projection(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, checked = localized_hooks()
    outcome, provider = run(hooks)
    assert outcome.artifact is not None
    assert len(checked) == 3
    assert sum(c["disclosure_source"]["source_kind"] == "assessment_missing_fact" for c in checked) == 2
    assert sum(c["disclosure_source"]["source_kind"] == "assessment_safety_review" for c in checked) == 1
    assert len(outcome.disclosed_absences) == 2
    assert outcome.artifact["disclosure_provenance"] == outcome.disclosure_provenance
    assert len(provider.calls) == 3
    assert all(not text.startswith("Not stated in the plan") for text in outcome.disclosed_absences)
    # The bench plan's only undisclosed empty sections were the home-monitoring
    # and clearance sections retired on 2026-10-01. The bench author writes no
    # plan-level goals and declares none omitted, which is now disclosed (CB§12).
    assert outcome.availability_notices == [{"kind": "section_not_stated", "path": "goals"}]


@pytest.mark.parametrize("kwargs", [{"duplicate": True}])
def test_actual_pipeline_refuses_a_duplicate_translation_verdict(monkeypatch, kwargs):
    """A verifier answering one claim twice is a broken contract, still fatal."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, _ = localized_hooks(**kwargs)
    outcome, _ = run(hooks)
    assert no_authored_content(outcome.artifact)


@pytest.mark.parametrize("kwargs", [{"reject": True}, {"omit": True}])
def test_a_disclosure_that_stays_unverified_is_delivered_as_the_servers_sentence(
    monkeypatch, kwargs
):
    """Job a4925737 was verified 57/58 and FAILED claim_unverified over one
    absence sentence (37 such rejections in 13 jobs over 48 h, 2 dead jobs).
    A refused or unanswered translation no longer kills the job: the row
    carries the server's own source sentence, the finding names it, and
    approval waits for the doctor's confirmation."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, _ = localized_hooks(**kwargs)
    outcome, _ = run(hooks)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert outcome.artifact is not None
    rows = outcome.artifact["disclosure_provenance"]
    assert len(rows) == 3
    assert sum(row["source_kind"] == "assessment_safety_review" for row in rows) == 1
    for row in rows:
        assert row["verification"] == "server_source_sentence"
        assert row["text"] == row["source_text"]
        if row["source_kind"] == "assessment_missing_fact":
            assert row["text"].endswith("not stated.")
    finding = next(f for f in outcome.findings if f.get("kind") == "disclosure_awaiting_doctor")
    assert sorted(finding["paths"]) == sorted(row["claim_path"] for row in rows)
    from app.features.plan_generation.application.approval_use_case import (
        disclosures_awaiting_doctor,
    )

    result = {"__meta": {"artifact": outcome.artifact}}
    assert sorted(disclosures_awaiting_doctor(result)) == sorted(finding["paths"])
    # A confirmation without the content it confirmed counts for nothing (P4);
    # the server's record names the sentences and is bound to them.
    result["__meta"]["disclosure_confirmation"] = {"state": "CONFIRMED"}
    assert sorted(disclosures_awaiting_doctor(result)) == sorted(finding["paths"])
    from app.features.plan_generation.application.review_binding import paths_subject

    result["__meta"]["disclosure_confirmation"] = {
        "state": "CONFIRMED",
        "claim_paths": list(finding["paths"]),
        "subject_fingerprint": paths_subject(result, finding["paths"]),
    }
    assert disclosures_awaiting_doctor(result) == []


def test_a_refused_disclosure_translation_is_withheld_for_the_doctor_and_its_source_is_immutable(monkeypatch):
    """Was: the bounded translation repair is independent and source-immutable.
    No repair exists under the three-call contract (owner, 2026-10-09): a
    translation VERIFY refuses (even marked repairable) is withheld and named to
    the doctor, nothing rewrites it, and the immutable source text is what the
    plan discloses, after exactly three calls and one verification round."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, checked = localized_hooks(reject=True, repair=True)
    outcome, provider = run(hooks)
    assert outcome.artifact is not None
    assert [c.stage for c in provider.calls] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    assert len(outcome.logical_stages) == 3
    assert len(checked) == 3, "one verification round"
    assert sum(c["disclosure_source"]["source_kind"] == "assessment_safety_review" for c in checked) == 1
    assert outcome.disclosed_absences == [
        "Not stated in the case: Allergy history is not stated.",
        "Not stated in the case: Current eGFR beyond 53 is not stated.",
    ]
    assert not [s for s in outcome.artifact["statements"] if s.get("disclosure_source")]
    refused = sorted(c["claim_path"] for c in checked)
    assert set(refused) <= set(outcome.withheld_paths)
    finding = next(f for f in outcome.findings if f["kind"] == "disclosure_awaiting_doctor")
    assert sorted(finding["paths"]) == refused


@pytest.mark.parametrize("prefix", ["", "plan.", "/", " "])
def test_author_cannot_forge_normalized_server_disclosure_paths(monkeypatch, prefix):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, _ = localized_hooks()
    original = hooks["author_grounded_rehabilitation_plan"]

    def forge(req, value):
        result = original(req, value)
        path = PREFIX + result["localized_disclosures"][0]["disclosure_id"]
        if prefix == "/":
            path = path.replace(".", "/")
        result["statements"][0]["claim_path"] = prefix + path
        return result

    outcome, provider = run({**hooks, "author_grounded_rehabilitation_plan": forge})
    assert no_authored_content(outcome.artifact)
    assert not any(call.tool_name == "verify_complete_artifact" for call in provider.calls)


def test_equal_translations_of_different_sources_are_independent_questions(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, checked = localized_hooks()
    original_author = hooks["author_grounded_rehabilitation_plan"]
    original_verify = hooks["verify_complete_artifact"]
    seen: dict = {}

    def author(req, value):
        result = original_author(req, value)
        for row in result["localized_disclosures"]:
            row["text"] = "Allergy history is not stated."
        return result

    def verify(req, value):
        result = original_verify(req, value)
        source_rows = [
            s for s in resolved_wire_claims(json.loads(req.user_message))
            if s.get("disclosure_source", {}).get("source_kind") == "assessment_missing_fact"
        ]
        assert len(source_rows) == 2
        seen["wrong_path"] = source_rows[1]["claim_path"]
        for row in result["verdicts"]:
            if row["claim_path"] == seen["wrong_path"]:
                row.update(verdict="LANGUAGE_MEANING_ERROR", repairable=False)
        return result

    outcome, _ = run(
        {**hooks, "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify}
    )
    assert len(checked) == 3
    # Two questions, two answers: the refused translation is NOT carried by
    # its twin's SUPPORTED verdict. It is delivered as the server's own
    # sentence for the doctor to confirm; the supported one stays verified.
    assert outcome.artifact is not None
    wrong_path = seen["wrong_path"]
    rows = {row["claim_path"] if "claim_path" in row else PREFIX + row["disclosure_id"]: row
            for row in outcome.artifact["disclosure_provenance"]}
    assert rows[wrong_path]["verification"] == "server_source_sentence"
    assert rows[wrong_path]["text"] == rows[wrong_path]["source_text"]
    supported = [r for r in rows.values()
                 if r["verification"] == "verified" and r["source_kind"] == "assessment_missing_fact"]
    assert len(supported) == 1 and supported[0]["text"] == "Allergy history is not stated."
    assert sum(r["source_kind"] == "assessment_safety_review" for r in rows.values()) == 1
    finding = next(f for f in outcome.findings if f.get("kind") == "disclosure_awaiting_doctor")
    assert finding["paths"] == [wrong_path]


def test_disclosure_source_cannot_justify_an_ordinary_clinical_claim(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    hooks, _ = localized_hooks()
    original = hooks["verify_complete_artifact"]
    forged_path = []

    def verify(req, value):
        result = original(req, value)
        payload = json.loads(req.user_message)
        source_id = payload["shared_context"]["required_disclosures"][0]["disclosure_id"]
        ordinary = next(
            row
            for row in payload["claims"]
            if row["claim_path"].startswith("statements.") and not row.get("disclosure_source")
        )
        forged_path.append(ordinary["claim_path"])
        for row in result["verdicts"]:
            if row["claim_path"] == ordinary["claim_path"]:
                row.update(source_ids=[source_id], verdict="SUPPORTED")
        return result

    # Bypass the provider's earlier schema gate to keep testing the independent
    # runtime source-membership guard with an intentionally invalid response.
    import asyncio
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_final_plan_contract import CASE

    pipe = CandidatePipeline(
        llm=SchemaDrivenProvider(hooks={**hooks, "verify_complete_artifact": verify}),
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"])
    )
    assert outcome.artifact is not None
    refused = next(
        row for row in outcome.artifact["verdicts"] if row["claim_path"] == forged_path[0]
    )
    assert refused["verdict"] == "UNSUPPORTED"
    assert "SOURCE_ID_NOT_RETRIEVED" in refused["reason_codes"]


def test_conflict_source_uses_same_verified_contract_without_becoming_a_missing_fact():
    from app.features.plan_generation.application.disclosure_localization import (
        conflict_disclosure_sources,
    )

    source = assessment()
    source["_required_context_disclosures"] = conflict_disclosure_sources(
        [
            {
                "rule_kind": "FACT_CONTRADICTION",
                "subject": "laterality",
                "detail": "Source A says left; source B says right; policy: PROCEED",
            }
        ]
    )
    claims = disclosure_claims(source, authored(source))
    result = verified_disclosures(source, claims, supported(claims))
    assert [r["source_kind"] for r in result] == ["assessment_missing_fact", "assessment_conflict"]
    assert result[1]["source_text"] == "laterality: Source A says left; source B says right"
