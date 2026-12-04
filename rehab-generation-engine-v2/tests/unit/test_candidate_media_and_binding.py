"""The media contract, the plan body, the fifth origin, and what a doctor approves.

Four requirements of the three-layer contract that are not about call counts:

* an exercise and its demonstration video are different things, and video
  availability must never influence which exercise a patient is given;
* the delivered plan has a shape — `plan: {"type": "object"}` checked nothing;
* a clinician's instruction is its own origin, not the patient reporting;
* nothing reaches a patient without a doctor approving THIS artifact.

No test here makes a provider call.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import (
    UNSIGNED_ARTIFACT_FIELDS,
    CandidatePipeline,
    artifact_signature,
    signable_payload,
    validate_plan_body,
)
from app.features.plan_generation.application.llm_functions import (
    AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT,
    PROVENANCE_CHANNELS,
)
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.never_fail_support import no_authored_content

CASE = (
    "68-year-old woman, five days after right total knee arthroplasty. "
    "Range of motion 0-70 degrees, pain 4/10, walking with a frame."
)


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    return dict(candidate_hooks.HOOKS)


def _run(provider):
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    return asyncio.run(
        pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1", "src-2"])
    )


def _plan_with_exercises(registry_ids):
    """The delivered plan, for the given registry ids.

    `None` is an exercise the catalog does not hold, which is a normal outcome.
    Built from the shared fixture so it stays the shape layer 2 authors.
    """
    return candidate_hooks.delivered_plan(registry_ids)


def _authoring(registry_ids):
    def hook(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"] = candidate_hooks.cite_retrieved(req, _plan_with_exercises(registry_ids))
        # Cover every exercise this plan holds: an exercise no statement names
        # is an exercise layer 3 never adjudicated.
        value["statements"] = [
            s for s in value["statements"] if not s["claim_path"].startswith("phases.")
        ] + candidate_hooks.statements_for_plan_exercises("src-1", 1, len(registry_ids))
        return value

    return hook


# ── the media contract: three states, none of which picks the exercise ────


def test_a_reviewed_registry_video_never_binds_its_catalogue_url(hooks):
    """BENCH-EX-0000 is the verified, reviewed row in the bench pool cycle.

    P3 native gateway root: it used to bind BOUND with its raw catalogue URL.
    Without the server's native admission (managed object + current source
    rights) the exercise is kept with an explicit reason and no address."""
    outcome = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    )
    binding = outcome.media_bindings[0]
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert binding["video"] is None
    exercise = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert exercise["video_url"] is None and exercise["exercise_id"] == "BENCH-EX-0000"
    assert "https://example.invalid/v" not in json.dumps(outcome.artifact["plan"])


def test_a_movement_needing_no_demonstration_gets_a_real_null(hooks):
    """BENCH-EX-0003 is the not_required row in the bench pool cycle."""
    outcome = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0003"])}
        )
    )
    binding = outcome.media_bindings[0]
    assert binding["media_state"] == "NOT_REQUIRED"
    assert binding["video"] is None
    assert outcome.artifact["plan"]["phases"][0]["exercises"][0]["video_url"] is None


def test_an_exercise_the_catalog_lacks_is_kept_for_the_doctor_to_supply(hooks):
    """A miss beside a bound exercise is normal (A-CLIN-2 needs one per phase)."""
    outcome = _run(
        SchemaDrivenProvider(
            hooks={
                **hooks,
                "author_grounded_rehabilitation_plan": _authoring([None, "BENCH-EX-0000"]),
            }
        )
    )
    binding = outcome.media_bindings[0]
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["video"] is None
    assert binding["registry_id"] is None
    # The exercise SURVIVES. Missing footage is not a reason to drop a movement
    # the patient needs.
    assert len(outcome.artifact["plan"]["phases"][0]["exercises"]) == 2


def test_a_registry_row_that_wants_a_video_and_has_none_asks_the_doctor(hooks):
    """The case the old fixture could not reach at all.

    BENCH-EX-0002 is `placeholder`: the registry holds the exercise, says a
    demonstration belongs with it, and has none. That is a DIFFERENT fact from
    an exercise the catalog never held, and it must reach the doctor as the same
    question with its registry id intact.
    """
    outcome = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0002"])}
        )
    )
    binding = outcome.media_bindings[0]
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["registry_id"] == "BENCH-EX-0002"
    # The registry's internal video_status is the operator's word, never shown
    # to the doctor (RG-6); the reason says what the doctor can do.
    assert "placeholder" not in binding["reason"]
    assert binding["reason"] == "the registry holds no reviewed demonstration for this exercise"
    assert len(outcome.artifact["plan"]["phases"][0]["exercises"]) == 1


def test_media_state_is_not_a_function_of_pool_position(hooks):
    """The fixture itself must not carry the correlation the tests deny.

    Even rows once had video and odd rows did not, so pool position and media
    state were the same fact and every media test ran on the one fixture that
    could not show independence.
    """
    from tests.bench.fixtures import bench_pool

    rows = bench_pool(12)
    even = {row.video_status for row in rows if int(row.exercise_id[-4:]) % 2 == 0}
    odd = {row.video_status for row in rows if int(row.exercise_id[-4:]) % 2 == 1}
    assert len(even) > 1 and len(odd) > 1, "parity still predicts media state"
    assert {"verified", "not_required", "placeholder", "unavailable"} <= {
        row.video_status for row in rows
    }


def test_the_three_states_are_reachable_in_one_plan(hooks):
    outcome = _run(
        SchemaDrivenProvider(
            hooks={
                **hooks,
                "author_grounded_rehabilitation_plan": _authoring(
                    ["BENCH-EX-0000", "BENCH-EX-0003", None]
                ),
            }
        )
    )
    # A reviewed video without server admission, a movement needing none, and
    # an exercise the catalog lacks: each states its own reason.
    assert [b["media_state"] for b in outcome.media_bindings] == [
        "DOCTOR_MAY_ADD",
        "NOT_REQUIRED",
        "DOCTOR_MAY_ADD",
    ]
    assert outcome.media_bindings[0]["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert "reason_code" not in outcome.media_bindings[2]


def test_media_availability_cannot_reach_the_author(hooks):
    """The author is never told which exercises have video, so it cannot prefer them."""
    provider = SchemaDrivenProvider(hooks=hooks)
    _run(provider)
    authoring = [c for c in provider.calls if c.stage == "author_grounded_rehabilitation_plan"]
    assert len(authoring) == 1
    row = CandidatePipeline._candidate_row(bench_pool(2)[0])
    for forbidden in ("video", "video_url", "video_status", "has_verified_video"):
        assert forbidden not in row


def test_an_author_that_supplies_its_own_video_is_refused(hooks):
    def sneaky(req, value):
        value = _authoring(["BENCH-EX-0000"])(req, value)
        value["plan"]["phases"][0]["exercises"][0]["video_url"] = "https://attacker.invalid/v"
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": sneaky})
    )
    assert outcome.disposition != "PROCEED"
    assert no_authored_content(outcome.artifact)


# ── the plan body is a plan, not merely an object ─────────────────────────


@pytest.mark.parametrize(
    "section",
    [
        "phases",
        "medication_schedule",
        "drug_interactions",
        "safety_alerts",
    ],
)
def test_a_plan_missing_a_required_section_is_refused(hooks, section):
    def missing(req, value):
        value = _authoring(["BENCH-EX-0000"])(req, value)
        value["plan"].pop(section)
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": missing})
    )
    assert outcome.disposition != "PROCEED"
    assert outcome.failure == "missing_required_fields"


def test_a_plan_with_no_phase_is_not_a_plan(hooks):
    def empty_phases(req, value):
        value = _authoring([])(req, value)
        value["plan"]["phases"] = []
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": empty_phases})
    )
    assert outcome.disposition != "PROCEED"


def test_an_exercise_without_a_dose_is_named_not_a_discarded_plan():
    """An exercise with no amount is a precise question on that exercise (PL-4),
    not a structural fault that discards the whole plan."""
    from app.features.plan_generation.application.candidate_pipeline import undosed_exercise_paths

    plan = candidate_hooks.delivered_plan(["BENCH-EX-0000"])
    exercise = plan["phases"][0]["exercises"][0]
    for key in ("sets", "reps", "duration_minutes", "intensity", "frequency",
                "rest_seconds", "hold_seconds", "days_per_week"):
        exercise.pop(key, None)
    assert not any("how to perform it" in problem for problem in validate_plan_body(plan))
    assert undosed_exercise_paths(plan) == ["phases.0.exercises.0"]


def test_the_conditional_sections_are_optional_and_absence_is_explainable(hooks):
    """Diet and supplements belong in a plan only when the case indicates them."""
    from app.features.plan_generation.application.llm_functions import delivered_plan_schema

    schema = delivered_plan_schema()
    required = set(schema["required"])
    # Optional in the delivered shape: present only when the case indicates them.
    for conditional in ("reassessment", "uncertainty"):
        assert conditional not in required
        assert conditional in schema["properties"]
    assert "omitted_sections" in schema["properties"]

    def with_omissions(req, value):
        value = _authoring(["BENCH-EX-0000"])(req, value)
        value["plan"]["omitted_sections"] = [
            {"section": "diet", "reason": "no nutritional indication in this case"}
        ]
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": with_omissions})
    )
    assert outcome.disposition == "PROCEED"
    assert outcome.artifact["plan"]["omitted_sections"][0]["section"] == "diet"


# ── the fifth origin ──────────────────────────────────────────────────────


def test_a_clinician_instruction_has_its_own_origin():
    """A restriction a surgeon gave is not the patient reporting something."""
    assert "CLINICIAN_FACT" in PROVENANCE_CHANNELS
    assert len(PROVENANCE_CHANNELS) == 5
    assert "CLINICIAN_FACT" in AUTHOR_GROUNDED_REHABILITATION_PLAN_PROMPT


def test_a_clinician_fact_claim_survives_admission(hooks):
    def clinician(req, value):
        value = _authoring(["BENCH-EX-0000"])(req, value)
        value["statements"][0]["provenance"] = {
            "channel": "CLINICIAN_FACT",
            "clinician_fact_id": "src-1",
        }
        return value

    outcome = _run(
        SchemaDrivenProvider(hooks={**hooks, "author_grounded_rehabilitation_plan": clinician})
    )
    assert outcome.disposition == "PROCEED"
    assert "statements.0" in {s["claim_path"] for s in outcome.artifact["statements"]}


# ── artifact binding, and the doctor who must still say yes ───────────────


def _signature_of(artifact, **overrides):
    """What this artifact would sign as, with the given fields changed."""
    payload = dict(artifact)
    payload.update(overrides)
    return artifact_signature(payload)


def test_the_artifact_leaves_awaiting_a_doctor(hooks):
    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    ).artifact
    assert artifact["approval_state"] == "AWAITING_DOCTOR_REVIEW"
    assert len(artifact["artifact_signature"]) == len("hs256v1:") + 64  # keyed (audit R8)
    assert _signature_of(artifact) == artifact["artifact_signature"]


def test_an_edited_dose_does_not_carry_the_approved_signature(hooks):
    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    ).artifact
    edited = json.loads(json.dumps(artifact["plan"]))
    edited["phases"][0]["exercises"][0]["reps"] = 30
    assert _signature_of(artifact, plan=edited) != artifact["artifact_signature"]


def test_a_video_swapped_after_approval_does_not_carry_the_signature(hooks):
    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    ).artifact
    tampered = json.loads(json.dumps(artifact["media_bindings"]))
    tampered[0]["video"] = "https://attacker.invalid/v"
    assert _signature_of(artifact, media_bindings=tampered) != artifact["artifact_signature"]


def test_the_signature_covers_the_policy_that_graded_it(hooks):
    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    ).artifact
    assert _signature_of(artifact, policy_version="other") != artifact["artifact_signature"]
    assert _signature_of(artifact, policy_hash="0" * 64) != artifact["artifact_signature"]


def test_the_signature_covers_everything_but_the_approval_record(hooks):
    """An allowlist signs what someone remembered; a deny list fails safe."""
    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    ).artifact
    signed = set(signable_payload(artifact))
    assert set(artifact) - signed == UNSIGNED_ARTIFACT_FIELDS & set(artifact)
    for field in (
        "withheld",
        "model_authored_exercises",
        # The progress phases, named apart from the plan's clinical phases.
        "progress_phases",
        "contract_version",
        "disposition",
        "subject",
    ):
        assert field in signed, f"{field} is content and must be signed"


def test_hiding_a_withheld_claim_does_not_carry_the_signature(hooks):
    """A doctor reading 'nothing was withheld' must be reading the truth."""
    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    ).artifact
    assert _signature_of(artifact, withheld=["something the doctor should have seen"]) != (
        artifact["artifact_signature"]
    )


def test_approving_does_not_invalidate_the_signature(hooks):
    """The approval record is the decision, not the thing decided about."""
    from app.features.plan_generation.application.candidate_delivery import approve, may_deliver

    artifact = _run(
        SchemaDrivenProvider(
            hooks={**hooks, "author_grounded_rehabilitation_plan": _authoring(["BENCH-EX-0000"])}
        )
    ).artifact
    approved, approval = approve(artifact, doctor_id=3, approved_at="2026-09-03T00:00:00Z")
    assert artifact_signature(approved) == artifact["artifact_signature"]
    assert may_deliver(approved, approval).permitted is True


def test_the_real_registry_pool_is_not_ordered_by_video():
    """The channel the author could infer video from, if it existed.

    Video status was once the PRIMARY sort of the truncated candidate pool, and
    lexically at that, so the class that deliberately needs no demonstration
    sorted below dead URLs and 145 of 328 clinically active cardiac exercises
    were unreachable. The author never sees a video field, but an ordering
    correlated with video would leak the same preference through the door.
    """
    import inspect

    from app.features.plan_generation.infrastructure import exercise_repo

    source = inspect.getsource(exercise_repo)
    start = source.index("_ORDER_BY = (")
    clause = source[start : source.index(")", start)]
    for token in ("video", "has_verified", "media"):
        assert token not in clause.lower(), f"the pool ordering mentions {token!r}: {clause}"
    # And it orders by something clinical, rather than by nothing.
    assert "quality_score" in clause
