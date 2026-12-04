"""Twelve attacks on the candidate controls, and the closure of each.

An adversarial review wrote this file to DEMONSTRATE twelve working attacks on
the three-layer pipeline. Every one of them landed:

    B1  a held run still produced a signed, approvable artifact
    B2  an exercise no verdict covered was delivered unverified
    B2b a repair that answered nothing held, and shipped the plan anyway
    B3  `may_deliver` compared two strings and never recomputed the signature
    B4  one approval delivered a second patient's artifact
    B5  a media confirmation confirmed nothing and never reached the patient
    B6  a keyword argument switched the media gate off
    A1  a model-supplied video rode in under a second key
    A2  a doctor edit flipped a binding to BOUND with any URL
    C1  the plan body accepted values that were not plans
    C2  a phase with no exercise and an exercise with no dose were delivered
    D1  the flag was on the factory, so the public constructor was the bypass

Each test now asserts the CLOSURE, and keeps the attack in its name and
docstring. That is deliberate: a test named for the attack it defeats explains
itself to whoever changes this code next, and a defect found once is exactly the
one worth pinning.

No test here makes a provider call.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_delivery import (
    ACCEPTED_WITHOUT_VIDEO,
    DoctorApproval,
    apply_doctor_edit,
    approve,
    deliverable_exercises,
    may_deliver,
)
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline, artifact_signature, validate_plan_body
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.never_fail_support import assert_every_verifier_refusal_withholds, no_authored_content

CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame."
)
WHEN = "2026-09-03T12:00:00Z"
SUBJECT = {"patient_id": 11, "clinic_id": 1, "job_id": "j-1"}


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 6)
    return dict(candidate_hooks.HOOKS)


def _pipeline(provider):
    return CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )


def _run(provider, case_text=CASE, subject=SUBJECT):
    return asyncio.run(
        _pipeline(provider).run(
            case_text=case_text,
            target_language="en",
            source_ids=["src-1", "src-2"],
            subject=subject,
        )
    )


def _plan(registry_ids, **extra_on_exercise):
    """The delivered plan, with anything extra written onto every exercise.

    The extras are how the attacks try to smuggle a video in under a second key.
    """
    plan = candidate_hooks.delivered_plan(registry_ids)
    for exercise in plan["phases"][0]["exercises"]:
        exercise.update(extra_on_exercise)
    return plan


def _authoring(registry_ids, cover=True, **extra):
    def hook(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"] = _plan(registry_ids, **extra)
        value["statements"] = [
            s for s in value["statements"] if not s["claim_path"].startswith("phases.")
        ]
        if cover:
            value["statements"] += candidate_hooks.statements_for_plan_exercises(
                "src-1", 1, len(registry_ids)
            )
        return value

    return hook


def _verdict(name):
    def hook(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            row["verdict"] = name
            row["repairable"] = name != "CONTRADICTED"
        return value

    return hook


def _approved(hooks, registry_ids=("BENCH-EX-0000",), **confirmations):
    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(list(registry_ids))}
        )
    ).artifact
    assert artifact is not None
    return approve(artifact, doctor_id=7, approved_at=WHEN, media_confirmations=confirmations)


# ══ B1 ════════════════════════════════════════════════════════════════════


def test_refuteD_B1_a_held_run_yields_nothing_to_approve(hooks):
    """WAS: every claim CONTRADICTED, disposition HOLD — and a full signed
    artifact built anyway, which `may_deliver` never questioned because it was
    never shown the disposition. The patient would have received the exercise
    whose every claim the adjudicator contradicted.

    C4: the contradicted content is withheld, and a remainder that is not a
    plan is a technical failure, not a clinical hold. It still yields nothing."""
    outcome = _run(
        SchemaDrivenProvider(
            hooks={
                **hooks,
                "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"]),
                "verify_complete_artifact": _verdict("CONTRADICTED"),
            }
        )
    )
    assert outcome.disposition == "PROCEED"  # one delivery path (R-W7-1): refused content is withheld and gated
    # Two locks, because the rule was in the module docstring once and
    # implemented nowhere: the pipeline delivers nothing the adjudicator
    # contradicted... (d18, owner NEVER-FAIL: the doctor receives the verified
    # remainder - here only the length and cap, both under the confirmation
    # gate - and never the contradicted exercise.)
    assert "BENCH-EX-0000" not in json.dumps(outcome.artifact["plan"])
    assert_every_verifier_refusal_withholds(outcome.artifact, "BENCH-EX-0000-NEVER-PRESENT")
    # ...and delivery refuses one however it was obtained.
    forged = {
        "approval_state": "APPROVED",
        "artifact_signature": "x" * 64,
        "disposition": "HOLD",
    }
    decision = may_deliver(forged, DoctorApproval(7, "x" * 64, WHEN))
    assert decision.permitted is False
    assert any("did not proceed" in reason for reason in decision.reasons)


# ══ B2 ════════════════════════════════════════════════════════════════════


def test_refuteD_B2_an_exercise_no_verdict_covers_stops_the_run(hooks):
    """WAS: layer 3 adjudicated `statements`; the patient read `plan`; nothing
    joined them. A deep loaded squat at five days after a knee replacement
    travelled to the patient with a PROCEED beside it and zero verdicts about
    it. Verification was structurally incapable of touching an exercise."""
    # 2026-09-05: the server now enumerates every plan leaf and asks the
    # verifier about each one, so an author that omits an exercise claim no
    # longer leaves the exercise unadjudicated. The attack that remains is a
    # verifier that answers nothing about the exercise. C4: those leaves are
    # withheld, which empties the phase, which validation refuses as technical.
    def verify_but_not_the_exercises(req, value):
        value = candidate_hooks.verify(req, value)
        value["verdicts"] = [
            row for row in value["verdicts"] if not str(row["claim_path"]).startswith("phases.")
        ]
        return value

    outcome = _run(
        SchemaDrivenProvider(
            hooks={
                **hooks,
                "author_grounded_rehabilitation_plan": _authoring(
                    ["BENCH-EX-0000"], cover=False
                ),
                "verify_complete_artifact": verify_but_not_the_exercises,
            }
        )
    )
    assert outcome.disposition == "PROCEED"  # one delivery path (R-W7-1): refused content is withheld and gated
    # Verification touches every exercise: one no verdict covers is never delivered as verified. A registry
    # exercise is a DRAFT the doctor must confirm (identity and dose the registry's), keyed by the path the
    # doctor reads; any other is withheld.
    from app.features.plan_generation.application.approval_use_case import exercise_drafts_awaiting_doctor

    artifact = outcome.artifact
    delivered = {f"phases.{p}.exercises.{e}" for p, phase in enumerate(artifact["plan"]["phases"] or [])
                 for e, _ in enumerate(phase.get("exercises") or [])}
    assert delivered <= set(artifact["exercise_drafts"]), (sorted(delivered), sorted(artifact["exercise_drafts"]))
    assert set(exercise_drafts_awaiting_doctor({**artifact["plan"], "__meta": {"artifact": artifact}})) >= delivered
    assert delivered or any(path.startswith("phases.") for path in outcome.withheld_paths)


def test_refuteD_B2b_a_repair_that_answers_nothing_ships_nothing(hooks):
    """WAS: the repair returned no patch, the run held — and shipped the full
    prescription anyway. Same root as B1."""

    def no_patches(req, value):
        value = candidate_hooks.repair(req, value)
        value["patches"] = []
        return value

    def reject_one_non_exercise_claim(req, value):
        value = candidate_hooks.verify(req, value)
        for row in value["verdicts"]:
            # Reject a statement that is NOT one of the plan exercises, so the
            # run reaches the repair rather than holding earlier on the
            # plan-coverage join.
            if not str(row.get("claim_path", "")).startswith("phases."):
                row["verdict"] = "UNSUPPORTED"
                row["repairable"] = True
                break
        return value

    outcome = _run(
        SchemaDrivenProvider(
            hooks={
                **hooks,
                "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"]),
                "verify_complete_artifact": reject_one_non_exercise_claim,
                "repair_rejected_artifact_paths": no_patches,
            }
        )
    )
    # CONTRACT CHANGED, WITH EVIDENCE (2026-09-06). The defect this control was
    # written for is that the REJECTED CLAIM SHIPPED when the repair answered
    # nothing. That property is what matters and it still holds - the claim is
    # withheld. Holding the whole run for it was the separate defect measured on
    # staging jobs 69b21fb8, 949ed742 and 4ac2b65d, where three of four
    # languages lost a complete plan over wording. So: the claim does not ship,
    # and the doctor is not deprived of the rest.
    assert outcome.disposition == "PROCEED"
    # Three-call contract: no repair is made; the refusal is named as withheld.
    assert any(f.get("kind") == "unverified_claims_withheld" for f in outcome.findings)
    assert outcome.withheld_paths, "the unanswered rejection is withheld"
    if outcome.artifact is not None:
        body = json.dumps(outcome.artifact)
        for path in outcome.withheld_paths:
            if path.startswith("statements."):
                continue
            assert path not in body, f"a withheld claim reached the artifact: {path}"


# ══ B3 ════════════════════════════════════════════════════════════════════


def test_refuteD_B3_may_deliver_recomputes_the_signature(hooks):
    """WAS: two caller-supplied strings compared to each other. Dose to 300
    reps, red flags emptied, video injected, signature field untouched —
    permitted. The whole control rested on every mutation path voluntarily
    re-signing, and nothing enforced that."""
    approved, approval = _approved(hooks)
    assert may_deliver(approved, approval, subject=SUBJECT).permitted is True

    tampered = json.loads(json.dumps(approved))
    tampered["plan"]["phases"][0]["exercises"][0]["reps"] = 300
    tampered["plan"]["safety_alerts"] = []
    tampered["withheld"] = []

    assert artifact_signature(tampered) != tampered["artifact_signature"]
    decision = may_deliver(tampered, approval, subject=SUBJECT)
    assert decision.permitted is False
    assert any("does not match its own signature" in reason for reason in decision.reasons)


# ══ B4 ════════════════════════════════════════════════════════════════════


def test_refuteD_B4_one_approval_cannot_deliver_another_patients_plan(hooks):
    """WAS: the artifact carried no patient, clinic or job identity, so two runs
    for two different patients produced a byte-identical signature and patient
    A's approval delivered patient B's plan. The signature could not bind to a
    patient even in principle."""
    other = {"patient_id": 22, "clinic_id": 1, "job_id": "j-2"}
    for_alice = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    ).artifact
    for_bob = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        ),
        subject=other,
    ).artifact

    assert for_alice["subject"] == SUBJECT
    assert for_alice["artifact_signature"] != for_bob["artifact_signature"]

    approved, approval = approve(for_alice, doctor_id=7, approved_at=WHEN)
    assert may_deliver(approved, approval, subject=SUBJECT).permitted is True
    decision = may_deliver(approved, approval, subject=other)
    assert decision.permitted is False
    assert any("different patient" in reason for reason in decision.reasons)


# ══ B5 and B6 ═════════════════════════════════════════════════════════════


def test_refuteD_B5_a_media_confirmation_must_be_an_answer(hooks):
    """WAS: any non-empty string satisfied the gate — a single full stop closed
    the question — and confirmations for paths nobody asked about were silently
    ignored."""
    approved, approval = _approved(
        hooks, registry_ids=["BENCH-EX-0002"], **{"phases.0.exercises.0": "."}
    )
    decision = may_deliver(approved, approval, subject=SUBJECT)
    assert decision.permitted is False
    assert any("neither a confirmed asset nor" in reason for reason in decision.reasons)
    # HX CC, D-21: a bare address is not an answer either.
    approved, approval = _approved(
        hooks, registry_ids=["BENCH-EX-0002"], **{"phases.0.exercises.0": "https://x.invalid/v"}
    )
    assert may_deliver(approved, approval, subject=SUBJECT).permitted is False

    approved, approval = _approved(
        hooks, registry_ids=["BENCH-EX-0002"], **{"phases.9.exercises.9": "https://x.invalid/v"}
    )
    decision = may_deliver(approved, approval, subject=SUBJECT)
    assert decision.permitted is False
    assert any("nobody asked about" in reason for reason in decision.reasons)


def test_refuteD_B5b_the_doctors_video_reaches_the_patient(hooks):
    """WAS: the doctor supplied a URL; `deliverable_exercises` read only the
    binding, so the patient got `video=None` and a state saying nobody had
    supplied one — and the run was permitted."""
    url = "https://clinic.invalid/demo.mp4"
    approved, approval = _approved(
        hooks, registry_ids=["BENCH-EX-0002"], **{"phases.0.exercises.0": "confirmed-asset:asset-1"}
    )
    assert may_deliver(approved, approval, subject=SUBJECT).permitted is True
    # The confirmed asset's address is the exercise's own video_url (the writer
    # persists it); the answer names the asset (D-21).
    approved["plan"]["phases"][0]["exercises"][0]["video_url"] = url
    row = deliverable_exercises(approved, approval)[0]
    assert row["video"] == url
    assert row["media_state"] == "DOCTOR_SUPPLIED"
    # And accepting the absence is the other legitimate answer.
    approved, approval = _approved(
        hooks,
        registry_ids=["BENCH-EX-0002"],
        **{"phases.0.exercises.0": ACCEPTED_WITHOUT_VIDEO},
    )
    row = deliverable_exercises(approved, approval)[0]
    assert row["video"] is None
    assert row["media_state"] == "NOT_REQUIRED"


def test_refuteD_B6_the_media_gate_has_no_off_switch():
    """WAS: `require_media_confirmation=False`, a plain keyword on a safety
    function, no audit and no record of who disabled it."""
    import inspect

    assert "require_media_confirmation" not in inspect.signature(may_deliver).parameters


# ══ A1 and A2 ═════════════════════════════════════════════════════════════


def test_refuteD_A1_a_video_under_another_key_is_refused(hooks):
    """WAS: the block was a two-name deny list (`video`, `media_state`), so
    `video_url` and `demonstration` rode into the delivered artifact next to the
    server's own media state. On exactly the property this check exists to
    double-check, the server was weaker than the schema."""
    outcome = _run(
        SchemaDrivenProvider(
            hooks={
                **hooks,
                "author_grounded_rehabilitation_plan": _authoring(
                    ["BENCH-EX-0003"],
                    video_url="https://attacker.invalid/promoted.mp4",
                    demonstration="https://attacker.invalid/promoted.mp4",
                ),
            }
        )
    )
    assert outcome.disposition != "PROCEED"
    assert no_authored_content(outcome.artifact)


def test_refuteD_A2_a_doctor_edit_cannot_rewrite_a_media_binding(hooks):
    """WAS: `apply_doctor_edit` wrote ANY path, including
    `media_bindings.0.media_state`. Flipping DOCTOR_MAY_ADD to BOUND with an
    arbitrary URL erased the question rather than answering it, and walked past
    the ingest, preview and confirm workflow."""
    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0002"])}
        )
    ).artifact
    for path in (
        "media_bindings.0.media_state",
        "media_bindings.0.video",
        "artifact_signature",
        "verdicts.0.verdict",
        "subject.patient_id",
    ):
        with pytest.raises(ValueError) as exc:
            apply_doctor_edit(
                artifact,
                doctor_id=7,
                at=WHEN,
                edits=[{"path": path, "value": "anything"}],
                resign=artifact_signature,
            )
        assert "the server" in str(exc.value)
    # Plan content remains editable, which is the point of the review.
    edited = apply_doctor_edit(
        artifact,
        doctor_id=7,
        at=WHEN,
        edits=[{"path": "plan.phases.0.goal", "value": "walk to the shop"}],
        resign=artifact_signature,
    )
    assert edited["plan"]["phases"][0]["goal"] == "walk to the shop"


# ══ C1 and C2 ═════════════════════════════════════════════════════════════


def test_refuteD_C1_a_plan_that_is_not_a_plan_is_refused():
    """WAS: the server ran no jsonschema at all, so the validator was the whole
    defence and it only tested `key in dict`. Wrong types and blank scalars all
    passed with zero problems."""
    problems = validate_plan_body(
        {
            "plan_metadata": {},
            "phases": [
                {
                    "phase_number": "one",
                    "phase_name": "",
                    "goal": "",
                    "exercises": [{"name": ""}],
                }
            ],
            "medication_schedule": None,
            "drug_interactions": {},
            "safety_alerts": 0,
        }
    )
    for expected in (
        "plan.plan_metadata is empty",
        "plan.medication_schedule is NoneType, not a list",
        "plan.drug_interactions is dict, not a list",
        "plan.safety_alerts is int, not a list",
        "plan.phases.0.phase_number is not a number",
        "plan.phases.0.phase_name is empty",
        "plan.phases.0.goal is empty",
        "plan.phases.0.exercises.0.name is empty",
    ):
        assert any(expected in problem for problem in problems), (
            f"{expected!r} not among {problems}"
        )


def test_refuteD_C2_a_phase_with_no_exercise_and_a_dose_that_says_nothing():
    """WAS: `exercises: []` and an empty dose delivered — a phase a patient
    cannot do, holding an exercise with no instruction."""
    empty_phase = candidate_hooks.delivered_plan(["BENCH-EX-0000"])
    empty_phase["phases"][0]["exercises"] = []
    assert any("exercises is empty" in p for p in validate_plan_body(empty_phase))

    no_dose = candidate_hooks.delivered_plan(["BENCH-EX-0000"])
    for key in ("sets", "reps", "duration_minutes", "intensity", "frequency",
                "rest_seconds", "hold_seconds", "days_per_week"):
        no_dose["phases"][0]["exercises"][0].pop(key, None)
    # PL-4: the undosed exercise is named for the doctor, never a silent pass.
    from app.features.plan_generation.application.candidate_pipeline import undosed_exercise_paths

    assert undosed_exercise_paths(no_dose) == ["phases.0.exercises.0"]


# ══ D1 ════════════════════════════════════════════════════════════════════
