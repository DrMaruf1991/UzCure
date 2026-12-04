"""A raw catalogue URL is never plan media; only server-admitted managed objects are.

Defect reproductions (frozen P3 RED, astra-p3-native-gateway-red.xml) ported as
permanent regressions: a clinically reviewed registry row reached the final
binder and was emitted as BOUND with its raw static address, with no plan-use
source authority and no managed object. Clinical review is an exercise/video
association, not permission to deliver bytes; a URL is not an asset.

Rows, reviews and grants here are synthetic fixtures. No network, no paid call.
"""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from app.core.registry_media_authority import exercise_content_fingerprint, registry_media_review
from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.application.media_binding import (
    exercise_fingerprint,
    project_media_authority,
)
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
from app.models.exercise_library import ExerciseLibrary

URL = "https://staging.uzcure.com/media/exercise-videos/P3/P3.mp4"
PATH = "phases.0.exercises.0"
MANAGED = "/api/plans/jobs/job-1/media/11111111-1111-4111-8111-111111111111/content"


def row(*, reviewed=True):
    item = ExerciseLibrary(
        exercise_id="P3", canonical_name="Synthetic P3 movement",
        display_name={"en": "Synthetic P3 movement"},
        instructions={"en": "Synthetic test instruction."},
        specialty="msk", body_region="KNEE", category="mobility",
        applicable_conditions=["synthetic"], video_status="verified",
        video_url=URL, video_content_sha256="a" * 64,
        is_active=True, version=1,
    )
    if reviewed:
        item.video_content_review = {
            "status": "approved", "reviewed_by": "synthetic-doctor",
            "reviewed_at": datetime(2026, 10, 8, tzinfo=timezone.utc).isoformat(),
            "content_sha256": item.video_content_sha256, "video_url": URL,
            "exercise_fingerprint": exercise_content_fingerprint(item),
        }
        assert registry_media_review(item) is not None
    return item


def _bind(**kwargs):
    candidate = _row_to_registry(row())
    return bind_media(
        {"phases": [{"exercises": [{"exercise_id": "P3"}]}]},
        {"P3": candidate}, target_language="en", **kwargs,
    )


# ── defect reproductions (fail on a265056 by assertion) ──────────────────


def test_clinical_review_alone_cannot_create_raw_plan_binding():
    """Frozen P3 assertion, unchanged, plus the ledger: no raw address anywhere."""
    plan, ledger, _ = _bind()
    exercise = plan["phases"][0]["exercises"][0]
    assert exercise.get("video_url") != URL and exercise.get("video") != URL, (
        f"Clinical-only approval emitted raw video without plan-use authority: {ledger}"
    )
    assert URL not in json.dumps(plan) and URL not in json.dumps(ledger)
    assert ledger[0]["media_state"] != "BOUND"


def test_unadmitted_reviewed_video_preserves_exercise_with_explicit_reason():
    plan, ledger, _ = _bind()
    exercise = plan["phases"][0]["exercises"][0]
    # The exercise is kept, with its registry identity and reviewed text.
    assert exercise["exercise_id"] == "P3" and exercise["origin"] == "registry"
    assert exercise["name"] == "Synthetic P3 movement"
    assert exercise["instructions"] == "Synthetic test instruction."
    assert exercise["has_video"] is False and not exercise["video_url"]
    assert exercise["media_state"] == "unavailable"
    assert ledger[0]["media_state"] == "DOCTOR_MAY_ADD"
    assert ledger[0]["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert ledger[0]["registry_id"] == "P3"


def _historical_raw_bound():
    """A stored plan from before the fix: BOUND with the raw reviewed address."""
    current = row()
    exercise = {
        "exercise_id": "P3", "name": "Synthetic P3 movement",
        "instructions": "Synthetic test instruction.", "origin": "registry",
        "video_url": URL, "has_video": True, "media_state": "available",
    }
    plan = {
        "output_language": "en",
        "phases": [{"phase_number": 1, "exercises": [exercise]}],
        "__meta": {"safety": {"media_bindings": [{
            "claim_path": PATH, "registry_id": "P3", "media_state": "BOUND", "video": URL,
            "reason": "canonical registry video",
            "registry_content_review": dict(current.video_content_review),
            "canonical_video_url": URL,
            "bound_exercise_fingerprint": exercise_fingerprint(exercise),
        }]}},
    }
    return plan, current


def test_read_projection_never_serves_a_stored_raw_registry_binding():
    plan, current = _historical_raw_bound()
    projected = project_media_authority(plan, {"P3": registry_media_review(current)})
    exercise = projected["phases"][0]["exercises"][0]
    assert exercise["has_video"] is False and exercise["video_url"] != URL
    assert exercise["media_state"] != "available"


def test_approval_writer_never_publishes_a_raw_registry_address():
    plan, current = _historical_raw_bound()
    writer = SqlPlanWriter(None)
    writer._lookup_video = lambda _: (URL, None)
    writer._lookup_media_review = lambda _: registry_media_review(current)
    exercise = plan["phases"][0]["exercises"][0]
    video_url, _, source = writer._media_for_exercise(plan, PATH, "P3", exercise)
    assert video_url != URL and source != "registry"


# ── new contract (fail-first on a265056 by missing API, not a defect repro) ──


def _admitted(**overrides):
    review = dict(row().video_content_review)
    bound, _, _ = _bind()  # the final bound exercise the server admits against
    value = {
        "asset_id": "11111111-1111-4111-8111-111111111111",
        "managed_object_id": "22222222-2222-4222-8222-222222222222",
        "url": MANAGED, "registry_id": "P3", "registry_content_review": review,
        "exercise_fingerprint": exercise_fingerprint(bound["phases"][0]["exercises"][0]),
    }
    value.update(overrides)
    return value


def test_admitted_library_video_is_bound_and_released_by_plan_approval():
    """REWRITTEN (root V1, owner media rule 1, 2026-10-11). It pinned the admitted
    approved library video as DOCTOR_MAY_ADD / awaiting_confirmation with no
    video, i.e. a per-exercise doctor confirmation before any patient could get
    it (staging: 959 owner-approved videos, 0 of 24 exercises with a video). The
    owner rule: bound at generation, released by the plan approval. The managed
    path is still the only identity; the raw catalogue URL never appears."""
    from app.features.plan_generation.application.media_binding import confirmed_media
    from app.features.plan_generation.application.pipeline.registry_binding import registry_review_digest

    plan, ledger, _ = _bind(managed_media={PATH: _admitted()})
    exercise = plan["phases"][0]["exercises"][0]
    assert URL not in json.dumps(plan) and URL not in json.dumps(ledger)
    assert exercise["video_url"] == MANAGED and exercise["has_video"] is True
    assert exercise["media_state"] == "available"
    binding = ledger[0]
    assert binding["media_state"] == "BOUND" and binding["lifecycle"] == "library_bound"
    assert binding["release"] == "plan_approval" and binding["reason_code"] == "LIBRARY_VIDEO_BOUND"
    assert binding["preview_candidate_url"] == MANAGED
    assert binding["media_asset_id"] == "11111111-1111-4111-8111-111111111111"
    assert binding["managed_object_id"] == "22222222-2222-4222-8222-222222222222"
    assert binding["registry_review_digest"] == registry_review_digest(row().video_content_review)
    # The plan approval publishes it: no per-exercise confirmation record exists or is needed.
    plan["__meta"] = {"safety": {"media_bindings": ledger}}
    assert "confirmed_media" not in plan["__meta"]
    assert confirmed_media(plan, PATH, exercise)
    # An edited exercise is other content: the library binding no longer carries it.
    edited = deepcopy(exercise)
    edited["sets"] = 9
    assert not confirmed_media(plan, PATH, edited)


@pytest.mark.parametrize("overrides,reason", [
    ({"registry_id": "OTHER"}, "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"),
    ({"registry_content_review": {**row().video_content_review, "content_sha256": "b" * 64}},
     "NATIVE_MEDIA_REVIEW_CHANGED"),
    ({"url": URL}, "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"),
    ({"url": "https://other.invalid/api/plans/jobs/job-1/media/x/content?token=1"},
     "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"),
    ({"exercise_fingerprint": "c" * 64}, "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"),
    ({"managed_object_id": ""}, "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"),
])
def test_mismatched_or_raw_admission_outcomes_are_refused(overrides, reason):
    plan, ledger, _ = _bind(managed_media={PATH: _admitted(**overrides)})
    exercise = plan["phases"][0]["exercises"][0]
    assert exercise["media_state"] == "unavailable" and not exercise["video_url"]
    assert ledger[0]["reason_code"] == reason
    assert "preview_candidate_url" not in ledger[0]
    assert URL not in json.dumps(plan)


@pytest.mark.parametrize("reason", [
    "NATIVE_MEDIA_SOURCE_AUTHORITY_UNAVAILABLE",
    "NATIVE_MEDIA_STORAGE_UNAVAILABLE",
    "NATIVE_MEDIA_REVIEW_CHANGED",
    "NATIVE_MEDIA_ADMISSION_UNAVAILABLE",
])
def test_refused_admission_states_its_exact_reason(reason):
    plan, ledger, _ = _bind(managed_media={PATH: {"reason_code": reason}})
    assert ledger[0]["reason_code"] == reason
    assert plan["phases"][0]["exercises"][0]["media_state"] == "unavailable"


def test_unknown_admission_reason_is_not_trusted():
    _, ledger, _ = _bind(managed_media={PATH: {"reason_code": "LOOKS_FINE"}})
    assert ledger[0]["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"


def test_not_required_and_unreviewed_rows_are_unchanged():
    not_required = row()
    not_required.video_status = "not_required"
    plan, ledger, _ = bind_media(
        {"phases": [{"exercises": [{"exercise_id": "P3"}]}]},
        {"P3": _row_to_registry(not_required)}, target_language="en",
    )
    assert ledger[0]["media_state"] == "NOT_REQUIRED"
    assert plan["phases"][0]["exercises"][0]["media_state"] == "not_required"


def test_managed_projection_keeps_its_question_and_no_raw_url():
    plan, ledger, _ = _bind(managed_media={PATH: _admitted()})
    plan["__meta"] = {"safety": {"media_bindings": ledger}}
    before = deepcopy(plan)
    projected = project_media_authority(plan, {"P3": row().video_content_review})
    assert projected == before
    assert projected["__meta"]["safety"]["media_bindings"][0]["preview_candidate_url"] == MANAGED


# ── the final pipeline stage composes the server admission ───────────────


def _bench_run(media_admission=None, registry_ids=("BENCH-EX-0000",)):
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_media_and_binding import CASE, _authoring

    hooks = dict(candidate_hooks.HOOKS)
    old = candidate_hooks.AUTHORED_STATEMENT_COUNT
    candidate_hooks.AUTHORED_STATEMENT_COUNT = 20
    try:
        extra = {} if media_admission is None else {"media_admission": media_admission}
        pipeline = CandidatePipeline(
            llm=SchemaDrivenProvider(hooks={
                **hooks, "author_grounded_rehabilitation_plan": _authoring(list(registry_ids))}),
            evidence_retriever=BenchEvidence(),
            exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench", **extra,
        )
        return asyncio.run(pipeline.run(case_text=CASE, target_language="en",
                                        source_ids=["src-1", "src-2"]))
    finally:
        candidate_hooks.AUTHORED_STATEMENT_COUNT = old


def test_pipeline_without_server_admission_never_binds_the_raw_registry_url():
    outcome = _bench_run()
    exercise = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    assert exercise["video_url"] != "https://example.invalid/v"
    assert outcome.media_bindings[0]["media_state"] != "BOUND"
    assert "https://example.invalid/v" not in json.dumps(outcome.artifact["plan"])
    # Optional media never blocks generation: the plan and exercise exist.
    assert outcome.disposition == "PROCEED" and exercise["exercise_id"] == "BENCH-EX-0000"


def test_pipeline_binds_only_the_server_admitted_managed_object():
    calls = []

    async def admission(plan, registry):
        calls.append((deepcopy(plan), sorted(registry)))
        path = "phases.0.exercises.0"
        exercise = plan["phases"][0]["exercises"][0]
        return {path: {
            "asset_id": "33333333-3333-4333-8333-333333333333",
            "managed_object_id": "44444444-4444-4444-8444-444444444444",
            "url": "/api/plans/jobs/bench/media/33333333-3333-4333-8333-333333333333/content",
            "registry_id": exercise["exercise_id"],
            "registry_content_review": registry[exercise["exercise_id"]].video_content_review,
            "exercise_fingerprint": exercise_fingerprint(exercise),
        }}

    outcome = _bench_run(media_admission=admission)
    assert len(calls) == 1
    admitted_plan, _ = calls[0]
    # The server admits against the final bound exercise, never the raw URL.
    assert "https://example.invalid/v" not in json.dumps(admitted_plan)
    exercise = outcome.artifact["plan"]["phases"][0]["exercises"][0]
    binding = outcome.media_bindings[0]
    assert binding["preview_candidate_url"].endswith(
        "/media/33333333-3333-4333-8333-333333333333/content")
    # Owner media rule 1 (root V1): the admitted approved library video is bound
    # at generation, released by the plan approval (was: awaiting_confirmation).
    assert exercise["media_state"] == "available" and exercise["video_url"] == binding["preview_candidate_url"]
    # The admitted fingerprint is the persisted exercise's fingerprint.
    assert exercise_fingerprint(exercise) == exercise_fingerprint(admitted_plan["phases"][0]["exercises"][0])


def test_failing_admission_never_blocks_generation_and_states_the_reason():
    async def admission(plan, registry):
        raise RuntimeError("synthetic admission outage")

    outcome = _bench_run(media_admission=admission)
    assert outcome.disposition == "PROCEED"
    assert outcome.media_bindings[0]["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert outcome.artifact["plan"]["phases"][0]["exercises"][0]["exercise_id"] == "BENCH-EX-0000"


@pytest.mark.parametrize("current", ["changed", "withdrawn"])
def test_projection_closes_a_managed_preview_whose_review_is_no_longer_current(current):
    plan, ledger, _ = _bind(managed_media={PATH: _admitted()})
    plan["__meta"] = {"safety": {"media_bindings": ledger}}
    reviews = {"P3": {**row().video_content_review, "reviewed_at": "2026-10-09T00:00:00+00:00"}} \
        if current == "changed" else {}
    projected = project_media_authority(plan, reviews)
    exercise = projected["phases"][0]["exercises"][0]
    binding = projected["__meta"]["safety"]["media_bindings"][0]
    assert exercise["media_state"] == "unavailable" and not exercise["video_url"]
    assert binding["reason_code"] == "NATIVE_MEDIA_REVIEW_CHANGED"
    assert "preview_candidate_url" not in binding and "media_asset_id" not in binding
    # The stored artifact is never mutated by the read projection.
    assert plan["__meta"]["safety"]["media_bindings"][0]["preview_candidate_url"] == MANAGED


def test_projection_without_current_reviews_concludes_nothing():
    plan, ledger, _ = _bind(managed_media={PATH: _admitted()})
    plan["__meta"] = {"safety": {"media_bindings": ledger}}
    assert project_media_authority(plan, None) == plan
