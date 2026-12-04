"""ROOT V2: an undeliverable reviewed video never entered the missing-video chain.

Staging (engine 61743d5; probe V2: 11 of 12 refused reviewed-video occurrences on no
gap path): `registry_assets.missing_registry_assets` (:88-91) decided "video missing"
from the ROW (`has_verified_video and video_url`), and the pipeline ran that
discovery (candidate_pipeline ~2480) BEFORE native admission (~4484). A reviewed
row whose video admission then refused (NATIVE_MEDIA_STORAGE_UNAVAILABLE on 12 of
24 staging occurrences) was neither delivered nor routed to the gap path: no
video request, no internal shared search, no `none` state.

Invariant: ONE media-resolution stage, after the clinical content is settled:
admission first, then every occurrence whose video is not deliverable (refused,
unreviewed, or no library row) is a video gap - internal shared-association
search only (no automated external search, V3), recorded per final path, and the
exercise's lifecycle is `none` ("No internal video available -> + Add Video").
A deliverable (library_bound) or not-required video is never a gap.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from app.features.plan_generation.application.registry_assets import (
    AssetLookup,
    discover_missing_assets,
    missing_registry_assets,
)
from tests.bench.fixtures import bench_pool

ROW = replace(bench_pool(1)[0], instructions={"en": "x", "ru": "x", "uz-Latn": "x", "uz-Cyrl": "x"},
              has_verified_video=True, video_url="https://staging.uzcure.com/media/exercise-videos/a.mp4")
PLAN = {"phases": [{"exercises": [
    {"exercise_id": ROW.exercise_id, "need_id": "walk", "name": "Walking"},
    {"exercise_id": None, "need_id": "water", "name": "Water walking"},
]}]}
REFUSED = [
    {"claim_path": "phases.0.exercises.0", "registry_id": ROW.exercise_id, "media_state": "DOCTOR_MAY_ADD",
     "reason_code": "NATIVE_MEDIA_STORAGE_UNAVAILABLE"},
    {"claim_path": "phases.0.exercises.1", "registry_id": None, "media_state": "DOCTOR_MAY_ADD"},
]
BOUND = [{**REFUSED[0], "media_state": "BOUND", "reason_code": None}, REFUSED[1]]


def test_a_refused_reviewed_video_is_a_video_gap():
    requests = missing_registry_assets(PLAN, {ROW.exercise_id: ROW}, media_bindings=REFUSED, kinds=("video",))
    assert sorted((r["registry_id"], r["paths"][0]) for r in requests) == [
        ("", "phases.0.exercises.1"), (ROW.exercise_id, "phases.0.exercises.0")]


def test_a_deliverable_or_not_required_video_is_never_a_gap():
    requests = missing_registry_assets(PLAN, {ROW.exercise_id: ROW}, media_bindings=BOUND, kinds=("video",))
    assert [r["paths"] for r in requests] == [["phases.0.exercises.1"]]
    not_required = [{**BOUND[0], "media_state": "NOT_REQUIRED"}]
    assert missing_registry_assets({"phases": [{"exercises": [PLAN["phases"][0]["exercises"][0]]}]},
                                   {ROW.exercise_id: ROW}, media_bindings=not_required, kinds=("video",)) == []


def test_before_admission_no_video_is_judged_missing():
    """The pre-author discovery (no bindings yet) requests instructions/exercises only."""
    requests = missing_registry_assets(PLAN, {ROW.exercise_id: replace(ROW, has_verified_video=False, video_url=None)})
    assert "video" not in {r["asset_type"] for r in requests}


def test_the_media_stage_searches_internal_associations_only_and_marks_the_gap_none():
    seen = []

    class Repo:
        async def lookup_assets(self, requests):
            seen.extend(requests)
            return [AssetLookup(r.request_id, "NO_LIBRARY_VIDEO", "none", internal_state="NOT_FOUND",
                                external_state="DISABLED") for r in requests]

    receipts = asyncio.run(discover_missing_assets(
        Repo(), PLAN, {ROW.exercise_id: ROW}, media_bindings=REFUSED, kinds=("video",)))
    assert {r.asset_type for r in seen} == {"video"} and len(receipts) == 2
    assert all(r["external_state"] in {"DISABLED", "NOT_SEARCHED"} for r in receipts)


def test_through_the_pipeline_a_refused_admission_routes_to_the_gap_path(monkeypatch):
    """Bench pipeline: admission refuses the reviewed video; the media stage records a video gap at
    the exercise's final path and its binding states lifecycle `none`."""
    from tests.unit import test_orchestrator_registry_first_end_to_end as fixture

    original = fixture._registry

    def registry():
        rows, search_rows = original()
        rows = [replace(r, has_verified_video=True, video_status="verified",
                        video_url="https://staging.uzcure.com/media/exercise-videos/x.mp4",
                        video_content_review={"status": "approved", "reviewed_by": "owner",
                                              "reviewed_at": "2026-10-09T00:00:00+00:00",
                                              "content_sha256": "a" * 64, "exercise_fingerprint": "b" * 64,
                                              "video_url": "https://staging.uzcure.com/media/exercise-videos/x.mp4"})
                for r in rows]
        return rows, search_rows

    monkeypatch.setattr(fixture, "_registry", registry)

    async def refuse(plan, registry_rows):
        from app.features.plan_generation.application.pipeline.registry_binding import native_media_requests

        return {path: {"reason_code": "NATIVE_MEDIA_STORAGE_UNAVAILABLE"}
                for path, _, _ in native_media_requests(plan, registry_rows)}

    from app.features.plan_generation.application import candidate_pipeline

    original_init = candidate_pipeline.CandidatePipeline.__init__

    def init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self._media_admission = refuse

    monkeypatch.setattr(candidate_pipeline.CandidatePipeline, "__init__", init)
    outcome, *_ = fixture._run("v2", gap=False)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    refused = [b for b in outcome.media_bindings if b.get("reason_code") == "NATIVE_MEDIA_STORAGE_UNAVAILABLE"]
    assert refused, outcome.media_bindings
    video = [r for r in outcome.registry_targeting.get("asset_retrieval") or [] if r["asset_type"] == "video"]
    covered = {p for r in video for p in r["paths"]}
    assert {b["claim_path"] for b in refused} <= covered
    assert all(b["media_gap"]["external_state"] in {"DISABLED", "NOT_SEARCHED"} for b in refused)
    from app.features.plan_generation.application.review_exercises import exercise_semantics

    statuses = {row["path"]: row["media"]["status"] for row in exercise_semantics(outcome.artifact["plan"] | {
        "__meta": {"safety": {"media_bindings": outcome.media_bindings}}})}
    assert all(statuses[b["claim_path"]] == "none" for b in refused), statuses
    assert all(r["external_state"] in {"DISABLED", "NOT_SEARCHED"} for r in video)


from tests.unit.test_orchestrator_registry_first_end_to_end import _ledger_schema  # noqa: E402,F401 (fixture)
