"""A patient-label line nobody resolved is not sent; withheld text gates approval.

Admission refuses a request whose sources hold a patient-label line the
de-identifier cannot split (domain/patient_label_ambiguity.py). The pipeline
re-checks the same lines before its first provider request and stops unless the
doctor accepted generating without exactly those lines. When the doctor did,
the line's value is withheld whole (privacy as before) and the plan is not
approvable until the doctor records a review of the withheld words. A source the
de-identifier could not prepare at all also stops before any provider request.
All cases are synthetic; none describes what any staging job withheld.
"""
from __future__ import annotations

import asyncio
import json
from copy import deepcopy

import pytest

from app.core import phi_deid
from app.features.plan_generation.api.routes import _clinical_result_view
from app.features.plan_generation.application.approval_use_case import (
    SOURCE_PREPARATION_REVIEW_FLAG,
    ApprovePlanUseCase,
    EditPlanUseCase,
    source_preparation_awaiting_doctor,
)
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.domain.patient_label_ambiguity import ambiguous_label_keys
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.unit.test_a_plan_without_exercises_is_never_approved import _ack, _complete
from tests.unit.test_approval_binds_the_reviewed_revision_and_answers_media import _CurrentRepo, _Writer, _decision
from tests.unit.test_authoritative_sources_survive_selective_assessment import BASE, RecordingProvider
from tests.unit.test_generate_broadly_warn_precisely import _CurrentEditRepo, _edit


@pytest.fixture(autouse=True)
def bounded_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _run(text, accepted=(), released=()):
    provider = RecordingProvider(hooks=dict(candidate_hooks.HOOKS))
    provider.requests = []
    pipeline = CandidatePipeline(
        llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipeline.run(
        case_text=text, target_language="en", source_ids=["case_history"],
        source_texts={"case_history": text}, accepted_withheld_label_lines=tuple(accepted),
        released_label_lines=tuple(released),
    ))
    return outcome, provider.requests


def _boundary(request) -> str:
    return json.dumps([request.system, request.user_message], ensure_ascii=False)


# -- before and at the three provider calls ---------------------------------------

AUDIT_LINES = [
    "Patient: john smith, knee pain for 3 weeks.",
    "Patient: ALISHER has knee pain.",
    "Patient: 64-year-old man, taking Apixaban 5 mg twice daily.",
]


@pytest.mark.parametrize("line", AUDIT_LINES)
def test_an_unresolved_label_line_stops_before_any_provider_request(line):
    outcome, requests = _run(BASE + "\n" + line)
    assert requests == []
    assert outcome.physical_calls == 0
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "source_preparation_unresolved"


@pytest.mark.parametrize("line,names", [
    (AUDIT_LINES[0], ["john", "smith"]), (AUDIT_LINES[1], ["ALISHER"]), (AUDIT_LINES[2], []),
])
def test_an_accepted_label_line_is_withheld_whole_from_every_call(line, names):
    text = BASE + "\n" + line
    outcome, requests = _run(text, accepted=ambiguous_label_keys({"case_history": text}))
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(requests) == 3
    for request in requests:
        body = _boundary(request)
        for name in names:
            assert name not in body
        assert "source_preparation_redactions" in body
    assert outcome.source_preparation_redactions == [
        {"reason": "ambiguous_patient_descriptor", "clinical_content_may_have_been_withheld": True, "source_id": "case_history"}
    ]


def test_an_acceptance_for_other_lines_does_not_release_this_one():
    text = BASE + "\n" + AUDIT_LINES[0]
    outcome, requests = _run(text, accepted=["case_history#999#" + "0" * 20])
    assert requests == [] and outcome.failure == "source_preparation_unresolved"


def test_a_line_the_doctor_confirmed_identifier_free_reaches_every_call_as_written():
    line = "Patient: 64-year-old man, taking Apixaban 5 mg twice daily since 2026-09-14."
    text = BASE + "\n" + line
    outcome, requests = _run(text, released=ambiguous_label_keys({"case_history": text}))
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(requests) == 3
    for request in requests:
        assert line in _boundary(request)
    assert outcome.source_preparation_redactions == []
    assert outcome.attested_label_lines == 1


def test_a_release_made_for_different_text_stops_before_any_provider_request():
    confirmed = BASE + "\nPatient: 64-year-old man, taking Apixaban 5 mg twice daily."
    sent = BASE + "\nPatient: john smith, taking Apixaban 5 mg twice daily."
    outcome, requests = _run(sent, released=ambiguous_label_keys({"case_history": confirmed}))
    assert requests == []
    assert outcome.failure == "source_preparation_unresolved"


def test_a_restated_line_reaches_all_three_calls_with_its_clinical_detail():
    restated = "64-year-old man, taking Apixaban 5 mg twice daily since 2026-09-14."
    outcome, requests = _run(BASE + "\n" + restated)
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(requests) == 3
    for request in requests:
        assert "taking Apixaban 5 mg twice daily since 2026-09-14" in _boundary(request)
    assert outcome.source_preparation_redactions == []


def test_a_source_that_cannot_be_separated_stops_before_any_provider_request(monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(phi_deid, "_redact_patient_descriptors", broken)
    outcome, requests = _run(BASE + "\nPatient: Jane Smith, on apixaban 5 mg twice daily.")
    assert requests == []
    assert outcome.physical_calls == 0
    assert outcome.disposition == "TECHNICAL_FAILURE"
    assert outcome.failure == "local_runtime_failure"
    assert any("source preparation failed" in str(row.get("detail")) for row in outcome.findings)
    assert {row["reason"] for row in outcome.source_preparation_redactions} == {"source_preparation_failed"}
    # NEVER-FAIL d22: the protection is unchanged (nothing was sent); the
    # doctor receives a privacy draft that projects nothing of the case.
    from app.features.plan_generation.application import doctor_draft
    from tests.never_fail_support import assert_delivered_as_draft

    generated = assert_delivered_as_draft(outcome, cause=doctor_draft.PRIVACY_WITHHELD)
    assert "Jane Smith" not in generated.plan.model_dump_json()
    assert generated.plan.case_facts == []


# -- the approval gate ------------------------------------------------------------


def _withheld_plan() -> dict:
    # A schema-complete plan (as test_generate_broadly_warn_precisely builds its
    # acute plan) so the same fixture serves the edit and the approval.
    fixture = _complete()
    plan = candidate_hooks.delivered_plan(["EX-1"])
    plan["plan_metadata"].update(fixture["plan_metadata"])
    plan["phases"][0].update(phase_name="Early", goal="Reduce pain")
    plan["safety_alerts"] = deepcopy(fixture["safety_alerts"])
    plan["__meta"] = deepcopy(fixture["__meta"])
    meta = plan["__meta"]
    meta.setdefault("safety", {})["source_preparation_notices"] = [{
        "code": "SOURCE_PREPARATION_REDACTION",
        "redactions": [{"reason": "ambiguous_patient_descriptor", "clinical_content_may_have_been_withheld": True}],
    }]
    return plan


def _approve(repo, writer, media=("phases.0.exercises.0",)):
    return asyncio.run(ApprovePlanUseCase(repo, writer).execute(
        _decision(repo, expected_edit_count=repo.rec.edit_count, finding_dispositions=_ack(),
                  media_accepted_without_video=media)
    ))


def test_withheld_source_text_is_a_disclosure_line_never_an_approval_gate():
    """REWRITTEN 2026-10-11 (root G-B, owner rule: engine process states are never
    doctor tasks; source-preparation redaction -> disclosure line). The server's
    notice stays on the record and in the review queue as a `record`; approval no
    longer refuses with SOURCE_PREPARATION_UNREVIEWED (it refused 4 of 4 staging
    plans: 092c21f0, 8b29f360, bdd24020, 100cedf4)."""
    from app.features.plan_generation.application.review_contract import build_review

    repo, writer = _CurrentRepo(_withheld_plan()), _Writer()
    assert source_preparation_awaiting_doctor(repo.rec.result) == ["SOURCE_PREPARATION_REDACTION"]
    review = build_review(status="succeeded", episode_status="open", edit_count=0,
                          result=repo.rec.result, view=repo.rec.result)
    # UI-R9 (plan-review/1.2.0): a disclosure line is a read-only note, never a decision.
    assert not [i for i in review["decision_queue"] if i["kind"] == "source_preparation"]
    [line] = [i for i in review["notes"] if i["kind"] == "source_preparation"]
    assert (line["gate"], line["blocks_approval"], line["allowed_actions"]) == ("record", False, [])
    assert _approve(repo, writer).status == "approved"


def test_the_doctor_view_reaches_the_same_gate_decision():
    stored = _withheld_plan()
    view = _clinical_result_view(stored)
    assert source_preparation_awaiting_doctor(view) == source_preparation_awaiting_doctor(stored) != []


def test_the_doctors_review_is_recorded_and_then_approval_proceeds():
    repo, writer = _CurrentEditRepo(_withheld_plan()), _Writer()
    edited = deepcopy(repo.rec.result)
    edited.pop("__meta")
    edited["plan_metadata"][SOURCE_PREPARATION_REVIEW_FLAG] = True
    out = asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    stored = repo.updated
    review = stored["__meta"]["source_preparation_review"]
    assert review["state"] == "REVIEWED"
    assert review["doctor_id"] == 1 and review["revision"] == out.edit_count
    # The flag is not plan content, and the server's notice stays on the record.
    assert SOURCE_PREPARATION_REVIEW_FLAG not in stored["plan_metadata"]
    assert stored["__meta"]["safety"]["source_preparation_notices"]
    assert source_preparation_awaiting_doctor(stored) == []
    assert _approve(repo, writer).status == "approved"


def test_a_client_cannot_mark_the_review_by_writing_meta():
    repo = _CurrentEditRepo(_withheld_plan())
    edited = deepcopy(repo.rec.result)
    edited["__meta"]["source_preparation_review"] = {"state": "REVIEWED"}
    asyncio.run(EditPlanUseCase(repo).execute(_edit(edited, repo)))
    assert source_preparation_awaiting_doctor(repo.updated) == ["SOURCE_PREPARATION_REDACTION"]


def test_a_plan_without_withheld_text_is_not_gated():
    repo, writer = _CurrentRepo(_complete()), _Writer()
    assert source_preparation_awaiting_doctor(repo.rec.result) == []
    assert _approve(repo, writer, media=()).status == "approved"
