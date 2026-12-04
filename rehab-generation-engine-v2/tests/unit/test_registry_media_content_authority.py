"""Availability/manifest identity is never exercise-to-video review authority."""

from copy import deepcopy

import pytest

from app.core.registry_media_authority import exercise_content_fingerprint, registry_media_review
from app.features.plan_generation.api.routes import _clinical_result_view
from app.features.plan_generation.application.approval_use_case import _answer_media_questions, open_media_questions
from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.application.media_binding import (
    confirmed_media,
    exercise_fingerprint,
    project_media_authority,
)
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
from app.models.exercise_library import ExerciseLibrary
from app.models.rehab_plan import RehabPlan

URL = "https://staging.uzcure.com/media/exercise-videos/fixture/fixture.mp4"
PATH = "phases.0.exercises.0"


def row():
    return ExerciseLibrary(
        exercise_id="FIXTURE_MOVEMENT",
        canonical_name="Fixture movement",
        display_name={"en": "Fixture movement"},
        instructions={"en": "Fixture instruction"},
        video_url=URL,
        video_status="verified",
        approval_status="approved",
        updated_by="video_manifest_link",
        is_active=True,
    )


def historical():
    return {
        "output_language": "en",
        "phases": [
            {
                "phase_number": 1,
                "exercises": [
                    {
                        "name": "Fixture movement",
                        "instructions": "Fixture instruction",
                        "origin": "registry",
                        "video_url": URL,
                        "has_video": True,
                        "media_state": "available",
                    }
                ],
            }
        ],
        "__meta": {
            "safety": {
                "media_bindings": [
                    {
                        "claim_path": PATH,
                        "registry_id": "FIXTURE_MOVEMENT",
                        "media_state": "BOUND",
                        "video": URL,
                        "reason": "canonical registry video",
                    }
                ]
            }
        },
    }


def test_manifest_verified_is_not_public_content_authority():
    value = row().to_dict()
    assert value["has_video"] is False
    assert value["video_url"] is None


def test_real_registry_conversion_and_binder_keep_unreviewed_candidate_unbound():
    value = _row_to_registry(row())
    plan, bindings, _ = bind_media(
        {"phases": [{"exercises": [{"exercise_id": value.exercise_id}]}]},
        {value.exercise_id: value},
        target_language="en",
    )
    assert plan["phases"][0]["exercises"][0]["has_video"] is False
    assert bindings[0]["media_state"] == "DOCTOR_MAY_ADD"


def test_historical_doctor_projection_does_not_present_unreviewed_clip_as_available():
    original = historical()
    before = deepcopy(original)
    result = _clinical_result_view(original)
    exercise = result["phases"][0]["exercises"][0]
    assert exercise["has_video"] is False
    assert not exercise["video_url"]
    assert result["__meta"]["safety"]["media_bindings"][0]["media_state"] == "DOCTOR_MAY_ADD"
    assert original == before


def reviewed_row():
    value = row()
    value.video_content_sha256 = "a" * 64
    value.video_content_review = {
        "status": "approved",
        "reviewed_by": "fixture-doctor",
        "reviewed_at": "2026-10-01T10:00:00Z",
        "video_url": URL,
        "content_sha256": "a" * 64,
        "exercise_fingerprint": exercise_content_fingerprint(value),
    }
    return value


def test_recorded_review_alone_never_binds_its_address():
    """P3 native gateway root: a reviewed row used to bind BOUND with its raw
    address. The review survives conversion, but only a server-admitted
    managed object may become plan media (test_native_plan_media_binding)."""
    value = _row_to_registry(reviewed_row())
    assert value.video_content_review is not None
    plan, bindings, _ = bind_media(
        {"phases": [{"exercises": [{"exercise_id": value.exercise_id}]}]},
        {value.exercise_id: value},
        target_language="en",
    )
    plan["__meta"] = {"safety": {"media_bindings": bindings}}
    assert bindings[0]["media_state"] == "DOCTOR_MAY_ADD"
    assert bindings[0]["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert project_media_authority(plan, {value.exercise_id: value.video_content_review}) == plan
    assert URL not in str(plan)


def historical_bound(library):
    """A plan stored before the P3 fix: BOUND with the raw reviewed address."""
    review = dict(library.video_content_review)
    exercise = {
        "exercise_id": library.exercise_id, "name": library.canonical_name,
        "instructions": "Fixture instruction", "origin": "registry",
        "video_url": library.video_url, "has_video": True, "media_state": "available",
    }
    bindings = [{
        "claim_path": PATH, "registry_id": library.exercise_id, "media_state": "BOUND",
        "video": library.video_url, "reason": "canonical registry video",
        "registry_content_review": review, "canonical_video_url": review["video_url"],
        "bound_exercise_fingerprint": exercise_fingerprint(exercise),
    }]
    plan = {"phases": [{"phase_number": 1, "exercises": [exercise]}],
            "__meta": {"safety": {"media_bindings": bindings}}}
    return plan, bindings


@pytest.mark.parametrize(
    "field,value",
    [
        ("reviewed_by", ""),
        ("reviewed_at", "not-a-time"),
        ("content_sha256", "b" * 64),
        ("exercise_fingerprint", "b" * 64),
        ("video_url", URL + "?different"),
        ("status", "pending"),
    ],
)
def test_stale_or_incomplete_review_is_not_authority(field, value):
    exercise = reviewed_row()
    exercise.video_content_review[field] = value
    assert registry_media_review(exercise) is None
    assert _row_to_registry(exercise).has_verified_video is False


def test_changed_registry_instructions_invalidate_content_review():
    value = reviewed_row()
    value.instructions = {"en": "Changed movement"}
    assert registry_media_review(value) is None


def test_plan_scoped_confirmed_media_survives_unrelated_registry_quarantine():
    result = historical()
    exercise = result["phases"][0]["exercises"][0]
    result["__meta"]["confirmed_media"] = {
        PATH: {
            "asset_id": "fixture-asset",
            "url": URL,
            "exercise_fingerprint": exercise_fingerprint(exercise),
            "doctor_id": 7,
            "previewed_at": "2026-10-01T10:00:00Z",
            "content_sha256": "c" * 64,
        }
    }
    assert project_media_authority(result) == result


def test_old_bound_question_requires_real_confirmation_or_explicit_absence():
    projected = project_media_authority(historical())
    assert open_media_questions(projected)  # RG-5: open, never answered by the edit
    assert _answer_media_questions(projected, {PATH}) == ([], [PATH])
    assert projected["__meta"]["safety"]["media_bindings"][0]["preview_candidate_url"] == URL


def test_writer_cannot_restore_unreviewed_catalog_or_classify_bare_url_as_doctor_added():
    writer = SqlPlanWriter(None)
    writer._lookup_video = lambda _: (URL, None)
    writer._lookup_media_review = lambda _: None
    result = historical()
    exercise = result["phases"][0]["exercises"][0]
    assert writer._media_for_exercise(result, PATH, "FIXTURE_MOVEMENT", exercise) == (
        None,
        None,
        None,
    )
    assert writer._media_for_exercise(
        {}, PATH, "FIXTURE_MOVEMENT", {"name": "Fixture movement"}
    ) == (None, None, None)


@pytest.mark.parametrize("reviewed,changed", [(False, False), (True, False), (True, True)])
def test_manifest_import_never_issues_approval_and_preserves_exact_real_review(
    monkeypatch, tmp_path, reviewed, changed
):
    import sys
    from types import SimpleNamespace

    from app.scripts import link_exercise_videos as linker

    exercise = reviewed_row() if reviewed else row()
    previous = deepcopy(exercise.video_content_review)
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "ExerciseID,BlobPath\nFIXTURE_MOVEMENT,fixture/"
        + ("changed.mp4" if changed else "fixture.mp4")
        + "\n"
    , encoding="utf-8")
    db = SimpleNamespace(
        query=lambda _: SimpleNamespace(all=lambda: [exercise]),
        commit=lambda: None,
        close=lambda: None,
    )
    monkeypatch.setattr(linker, "SessionLocal", lambda: db)
    monkeypatch.setattr(linker, "refresh_cache", lambda _: None)
    monkeypatch.setenv("VIDEO_BASE_URL", "https://staging.uzcure.com/media/exercise-videos")
    monkeypatch.setattr(sys, "argv", ["linker", "--manifest", str(manifest), "--apply"])
    linker.main()
    assert exercise.video_status == ("verified" if reviewed and not changed else "pending_review")
    assert exercise.video_content_review == (previous if not changed else None)
    if changed:
        assert exercise.video_content_sha256 is None


def test_serialized_review_needs_independent_current_authority():
    value = _row_to_registry(reviewed_row())
    plan, bindings, _ = bind_media(
        {"phases": [{"exercises": [{"exercise_id": value.exercise_id}]}]},
        {value.exercise_id: value},
        target_language="en",
    )
    plan["__meta"] = {"safety": {"media_bindings": bindings}}
    assert project_media_authority(plan)["phases"][0]["exercises"][0]["has_video"] is False


@pytest.mark.parametrize(
    "change", ["unchanged", "wrong_url", "same_url_new_asset", "revoked", "changed_instructions"]
)
def test_a_stored_raw_registry_binding_reopens_as_the_doctors_question(change):
    """A stored BOUND raw address is never served, whatever the current review
    says ("unchanged" included since the P3 fix); it reopens for an explicit
    Doctor preview through the rights-checked import, or acceptance without."""
    current = reviewed_row()
    plan, bindings = historical_bound(current)
    if change == "wrong_url":
        bindings[0]["registry_content_review"]["video_url"] = "https://example.invalid/other.mp4"
    if change == "same_url_new_asset":
        current.video_content_sha256 = "b" * 64
    if change == "revoked":
        current.video_content_review["status"] = "revoked"
    if change == "changed_instructions":
        current.instructions = {"en": "Different movement"}
    fresh = registry_media_review(current)
    projected = project_media_authority(plan, {current.exercise_id: fresh} if fresh else {})
    assert projected["phases"][0]["exercises"][0]["has_video"] is False
    assert projected["__meta"]["safety"]["media_bindings"][0]["preview_candidate_url"] == URL


def test_forged_edit_metadata_cannot_close_review_and_unrelated_edit_keeps_question():
    import asyncio

    from app.features.plan_generation.application.approval_use_case import EditPlanUseCase
    from app.features.plan_generation.application.ports import JobRecord
    from app.features.plan_generation.domain import ApprovalDecision, ApprovalDecisionKind
    from tests.features.plan_generation.api.test_approval import _synthetic_plan

    original = _synthetic_plan()
    original["phases"][0]["exercises"][0].update(
        video_url=URL, has_video=True, media_state="available"
    )
    original.setdefault("__meta", {}).setdefault("safety", {})["media_bindings"] = [
        {
            "claim_path": PATH,
            "registry_id": "FIXTURE_MOVEMENT",
            "media_state": "BOUND",
            "video": URL,
        }
    ]
    # As production stores it: the English master and its four presentations.
    from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
    from tests.features.plan_generation.api.current_plan_fixture import edit_fields

    original = current_presentations(original)
    edited = project_media_authority(original)
    edited["phases"][0]["goal"] = "An updated fixture goal."
    edited["__meta"] = {
        "confirmed_media": {PATH: {"asset_id": "forged", "url": URL}},
        "safety": {"media_bindings": []},
    }

    class Repo:
        saved = None

        async def get(self, **kwargs):
            return JobRecord(
                job_id="fixture",
                status="succeeded",
                progress_step="done",
                result=original,
                error_code=None,
                error_message=None,
                created_at="2026-10-01T00:00:00Z",
                started_at=None,
                completed_at=None,
                edit_count=2,
            )

        async def update_result(self, **kwargs):
            self.saved = kwargs["result"]
            return 3

    repo = Repo()
    asyncio.run(
        EditPlanUseCase(repo).execute(
            ApprovalDecision(
                job_id="fixture",
                doctor_id=7,
                clinic_id=1,
                kind=ApprovalDecisionKind.EDIT,
                expected_edit_count=2,
                edited_result=edited,
                # The English view and its master, as the web client names them.
                **edit_fields(original),
            )
        )
    )
    assert repo.saved["__meta"]["safety"]["media_bindings"][0]["media_state"] == "DOCTOR_MAY_ADD"
    assert not repo.saved["__meta"].get("confirmed_media")
    assert open_media_questions(repo.saved)  # RG-5: open, never answered by the edit


def test_terminal_etag_changes_when_current_review_is_revoked_or_asset_changes():
    from app.features.plan_generation.api.routes import _media_authority_etag

    authority = {"FIXTURE_MOVEMENT": reviewed_row().video_content_review}
    original = _media_authority_etag('W/"same-job-revision"', authority)
    assert original != _media_authority_etag('W/"same-job-revision"', {})
    changed = deepcopy(authority)
    changed["FIXTURE_MOVEMENT"]["content_sha256"] = "c" * 64
    assert original != _media_authority_etag('W/"same-job-revision"', changed)
    assert original == _media_authority_etag('W/"same-job-revision"', deepcopy(authority))


def test_current_authority_fetch_is_one_batch_for_all_exercises():
    from app.features.plan_generation.infrastructure.registry_media_projection import (
        current_registry_media_reviews,
    )

    calls = []

    class Query:
        def filter(self, *args):
            return self

        def populate_existing(self):
            return self

        def all(self):
            calls.append("all")
            return [reviewed_row()]

    class DB:
        def query(self, *args):
            calls.append("query")
            return Query()

    result = historical()
    result["__meta"]["safety"]["media_bindings"] *= 40
    assert set(current_registry_media_reviews(DB(), result)) == {"FIXTURE_MOVEMENT"}
    assert calls == ["query", "all"]


def test_author_candidate_payload_excludes_media_authority_and_preview_urls():
    import json
    from dataclasses import replace

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline

    value = _row_to_registry(reviewed_row())
    original = CandidatePipeline._candidate_row(value, "en")
    changed = replace(
        value,
        video_url="https://secret.example/reviewed-clip",
        video_review_candidate_url="https://secret.example/pending-clip",
        video_content_review={"reviewed_by": "PRIVATE-ACTOR-MARKER"},
        has_verified_video=False,
    )
    assert CandidatePipeline._candidate_row(changed, "en") == original
    assert "PRIVATE-ACTOR-MARKER" not in json.dumps(original)


def test_executed_three_call_pipeline_does_not_send_media_review_to_provider(monkeypatch):
    import asyncio
    import json
    from dataclasses import replace

    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    selected = []
    counts = []
    for available in (False, True):
        captured = []

        class Provider(SchemaDrivenProvider):
            async def call_with_tool(self, req):
                captured.append(req.user_message + json.dumps(req.system))
                return await super().call_with_tool(req)

        pool = [
            replace(
                x,
                has_verified_video=available,
                video_url="https://private.example/ASSET-MARKER",
                video_review_candidate_url="https://private.example/CANDIDATE-MARKER",
                video_content_review={
                    **(x.video_content_review or {}),
                    "reviewed_by": "PRIVATE-ACTOR-MARKER",
                },
            )
            for x in bench_pool(24)
        ]
        provider = Provider(hooks=dict(candidate_hooks.HOOKS))
        pipeline = CandidatePipeline(
            llm=provider,
            evidence_retriever=BenchEvidence(),
            exercise_repo=BenchExerciseRepo(pool=pool),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        )
        outcome = asyncio.run(
            pipeline.run(
                case_text="68-year-old woman, five days after right total knee arthroplasty. Range of motion 0-70 degrees, pain 4/10, walking with a frame.",
                target_language="en",
                source_ids=["src-1", "src-2"],
            )
        )
        assert outcome.artifact is not None
        assert all(
            marker not in "\n".join(captured)
            for marker in ("ASSET-MARKER", "CANDIDATE-MARKER", "PRIVATE-ACTOR-MARKER")
        )
        selected.append(outcome.registry_pool_ids)
        counts.append(len(provider.calls))
    assert selected[0] == selected[1]
    assert counts == [3, 3]


def _locked_writer(registry_row):
    """A writer over a DB whose registry read records the lock it was taken under."""
    calls = []

    class Query:
        def filter(self, *args):
            return self

        def populate_existing(self):
            return self

        def with_for_update(self, **kwargs):
            calls.append(kwargs)
            return self

        def all(self):
            return [registry_row]

    class DB:
        def query(self, *args):
            return Query()

    return SqlPlanWriter(DB()), calls


def _reviewed_row():
    from tests.media_review_helpers import review_fixture_row

    reviewed = review_fixture_row(row())
    assert registry_media_review(reviewed) is not None
    return reviewed


def confirmed_native(review):
    """A plan whose Doctor confirmed the registry's managed demonstration for
    PATH, against `review` (media_service.confirm_preview, native branch)."""
    from app.features.plan_generation.application.pipeline.registry_binding import registry_review_digest

    managed = "/api/plans/jobs/fixture/media/fixture-asset/content"
    result = historical()
    exercise = result["phases"][0]["exercises"][0]
    exercise.update(video_url=managed, video_source="doctor_confirmed", media_asset_id="fixture-asset")
    result["__meta"]["safety"]["media_bindings"] = [{
        "claim_path": PATH, "registry_id": "FIXTURE_MOVEMENT", "media_state": "DOCTOR_MAY_ADD",
        "preview_candidate_url": managed, "media_asset_id": "fixture-asset", "managed_object_id": "object-1",
        "registry_review_digest": registry_review_digest(review),
    }]
    result["__meta"]["confirmed_media"] = {PATH: {
        "asset_id": "fixture-asset", "url": managed, "exercise_id": "FIXTURE_MOVEMENT",
        "exercise_fingerprint": exercise_fingerprint(exercise), "doctor_id": 7,
        "association": "doctor_confirmed_registry_native", "registry_exercise_id": "FIXTURE_MOVEMENT",
        "managed_object_id": "object-1", "registry_review_digest": registry_review_digest(review),
    }}
    assert confirmed_media(result, PATH, exercise)
    return result


def test_writer_rechecks_revocation_under_batch_lock_before_any_patient_write():
    """The registry review a confirmed demonstration was admitted against is
    revoked before approval writes: the writer, holding the registry rows'
    shared lock, refuses before any patient write.

    Before 38895a2 this test passed on an UNCONFIRMED raw address, which the
    projection strips whatever the reviews say - the comparison that refused
    every such plan (candidate04) and never proved a revocation. A Doctor-
    confirmed managed demonstration, the only video approval publishes, was kept
    by the projection whatever its review, so a revocation was never refused.
    """
    from app.features.plan_generation.domain import JobNotApprovable

    result = confirmed_native(registry_media_review(_reviewed_row()))
    revoked = row()  # the same exercise, its content review withdrawn
    assert registry_media_review(revoked) is None
    writer, calls = _locked_writer(revoked)
    with pytest.raises(JobNotApprovable, match="Video content review changed") as refused:
        writer._prepare_media_authority(result)
    assert refused.value.reason == "MEDIA_REVIEW_CHANGED"
    assert calls == [{"read": True}]


def test_writer_publishes_a_confirmed_demonstration_whose_review_still_stands():
    reviewed = _reviewed_row()
    writer, calls = _locked_writer(reviewed)
    writer._prepare_media_authority(confirmed_native(registry_media_review(reviewed)))
    assert calls == [{"read": True}]


def test_a_revoked_review_reopens_the_confirmed_demonstration_as_the_doctors_question():
    """What the doctor reads and approval resolves: the confirmed video is not
    attached, its confirmation no longer answers the question, and the reason
    is the changed review."""
    result = confirmed_native(registry_media_review(_reviewed_row()))
    projected = project_media_authority(result, {})
    exercise = projected["phases"][0]["exercises"][0]
    assert exercise["video_url"] == "" and exercise["has_video"] is False
    assert not confirmed_media(projected, PATH, exercise)
    binding = projected["__meta"]["safety"]["media_bindings"][0]
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["reason_code"] == "NATIVE_MEDIA_REVIEW_CHANGED"
    assert open_media_questions(deepcopy(projected))
    # Without the current reviews nothing is concluded (content routes recheck).
    assert project_media_authority(result) == result


def test_head_success_does_not_invent_content_review(monkeypatch):
    from app.services import video_verification as service
    from tests.unit.test_video_verification import _FakeDB

    value = row()
    value.video_status = "placeholder"
    monkeypatch.setattr(service, "_asset_exists", lambda *_: True)
    result = service.verify_exercise_videos(_FakeDB([value]))
    assert value.video_status == "pending_review"
    assert result["verified"] == 0


def test_patient_registry_fallback_cannot_bypass_review():
    from types import SimpleNamespace

    from app.api.endpoints.patient_exercises import _patient_visible_video

    for url in (None, URL):
        assert (
            _patient_visible_video(SimpleNamespace(video_url=url, video_source="registry"), row())
            is None
        )


def test_manifest_integrity_accepts_pending_review_without_calling_it_verified():
    from app.scripts.check_canonical_registry_integrity import inspect_registry

    value = row()
    value.video_status = "pending_review"
    result = inspect_registry(
        [value],
        [],
        [{"ExerciseID": value.exercise_id, "BlobPath": "fixture/fixture.mp4"}],
        "https://staging.uzcure.com/media/exercise-videos",
    )
    assert result["pass"] is True
    assert result["verified_video_rows"] == 0


def test_snapshot_sync_does_not_promote_availability_to_review():
    from types import SimpleNamespace

    from app.scripts.sync_canonical_registry_snapshot import reconcile

    value = row()
    value.video_status = "placeholder"
    value.version = 1

    class DB:
        def get_bind(self):
            return SimpleNamespace(url=SimpleNamespace(database="myrehab_staging"))

        def execute(self, *_):
            return SimpleNamespace(scalar=lambda: 0)

        def query(self, *_):
            return SimpleNamespace(with_for_update=lambda: SimpleNamespace(all=lambda: [value]))

    reconcile(
        DB(),
        [{"exercise_id": value.exercise_id, "video_status": "verified", "video_url": URL}],
        "fixturehash",
        apply=True,
    )
    assert value.video_status == "pending_review"


@pytest.mark.parametrize("registry_available", [False, True])
def test_provider_url_never_fills_missing_registry_video(registry_available):
    value = _row_to_registry(row())
    registry = {value.exercise_id: value} if registry_available else {}
    plan = {
        "phases": [
            {
                "exercises": [
                    {
                        "exercise_id": value.exercise_id,
                        "video_url": "https://invented.example/clip.mp4",
                        "has_video": True,
                    }
                ]
            }
        ]
    }
    if not registry_available:
        # An id that is not an offered row is an identity fault (RG-3): it is
        # refused before any media decision, never relabelled as authored.
        from app.features.plan_generation.application.candidate_pipeline import (
            RegistryTranslationUnavailable,
        )

        with pytest.raises(RegistryTranslationUnavailable):
            bind_media(plan, registry, target_language="en")
        return
    output, bindings, _ = bind_media(plan, registry, target_language="en")
    exercise = output["phases"][0]["exercises"][0]
    assert exercise["video_url"] is None and exercise["has_video"] is False
    assert bindings[0]["media_state"] == "DOCTOR_MAY_ADD"
    assert "invented.example" not in str(output) + str(bindings)


def test_materialized_tasks_use_current_batched_authority_and_tenant_parent():
    from types import SimpleNamespace as S

    from app.models.plan_exercise import PlanExercise
    from app.services.delivered_media_authority import task_media_urls

    library = reviewed_row()
    calls = []
    exercises = [
        S(
            id=i,
            plan_id=20,
            clinic_id=3,
            exercise_id=library.exercise_id,
            video_source=source,
            video_url=URL,
            phase_number=1, sort_order=100, exercise_name="Fixture movement",
        )
        for i, source in [(1, "registry"), (2, "doctor_added")]
    ]
    tasks = [
        S(id=i, plan_exercise_id=(i % 2) + 1, plan_id=20, clinic_id=3, exercise_video_url=URL)
        for i in range(40)
    ]

    plan = S(
        id=20, clinic_id=3, is_approved=True,
        ai_raw_response={
            "phases": [{"exercises": [{"name": "Fixture movement", "video_url": URL}]}],
            "__meta": {
                "confirmed_media": {PATH: {"asset_id": "fixture-confirmed", "url": URL,
                    "exercise_fingerprint": exercise_fingerprint({"name": "Fixture movement", "video_url": URL})}},
                "safety": {
                    "media_bindings": [
                        {
                            "registry_id": library.exercise_id,
                            "video": URL,
                            "registry_content_review": deepcopy(library.video_content_review),
                        }
                    ]
                }
            }
        },
    )

    class Query:
        def __init__(self, model):
            self.model = model

        def filter(self, *_):
            return self

        def populate_existing(self):
            return self

        def all(self):
            return (
                exercises
                if self.model is PlanExercise
                else [plan]
                if self.model is RehabPlan
                else [library]
            )

    class DB:
        def query(self, model):
            calls.append(model)
            return Query(model)

    db = DB()
    urls = task_media_urls(db, tasks)
    assert len(calls) == 3 and all(urls[t.id] == URL for t in tasks)
    # Same URL with newly recorded content is not the original approved asset.
    library.video_content_sha256 = "b" * 64
    library.video_content_review = {**library.video_content_review, "content_sha256": "b" * 64}
    assert task_media_urls(db, tasks)[0] is None
    tasks[1].exercise_video_url = None
    assert task_media_urls(db, tasks)[1] == URL
    library.video_content_review = None
    calls.clear()
    urls = task_media_urls(db, tasks)
    assert len(calls) == 3
    assert urls[0] is None and urls[1] == URL
    tasks[1].clinic_id = 99
    tasks[3].plan_id = 99
    urls = task_media_urls(db, tasks)
    assert 1 not in urls and 3 not in urls


def test_patient_slicer_never_serializes_unchecked_task_video():
    from types import SimpleNamespace as S

    from app.services.plan_slicer import PlanSlicer

    fields = {
        name: None
        for name in (
            "id",
            "plan_id",
            "exercise_name",
            "exercise_description",
            "prescribed_sets",
            "prescribed_reps",
            "prescribed_hold_seconds",
            "prescribed_duration_minutes",
            "exercise_thumbnail_url",
            "precautions",
            "stop_if_pain_exceeds",
            "status",
            "completed_sets",
            "completed_reps",
            "completed_duration_minutes",
            "pain_level_before",
            "pain_level_after",
        )
    }
    task = S(**fields, exercise_video_url=URL)
    assert PlanSlicer(None)._serialize_tasks([task])[0]["video_url"] is None

def test_historical_unbound_model_url_is_removed_without_becoming_doctor_suggestion():
    original = historical()
    original['phases'][0]['exercises'][0]['video_url'] = 'https://invented.example/model-clip.mp4'
    original['__meta']['safety']['media_bindings'] = []
    projected = project_media_authority(original)
    exercise = projected['phases'][0]['exercises'][0]
    binding = projected['__meta']['safety']['media_bindings'][0]
    assert not exercise['video_url'] and not exercise['has_video']
    assert not binding.get('preview_candidate_url')

def test_renamed_movement_does_not_keep_old_registry_preview_candidate():
    from app.features.plan_generation.application.media_binding import rebind_positional_metadata
    original = project_media_authority(historical())
    edited = deepcopy(original)
    edited['phases'][0]['exercises'][0]['name'] = 'Different movement'
    rebind_positional_metadata(original, edited)
    question = edited['__meta']['safety']['media_bindings'][0]
    assert question['media_state'] == 'DOCTOR_MAY_ADD'
    assert not question.get('preview_candidate_url')
