"""The registry video content review: who may record it, what it records, and when it lapses.

Root (audit D-17, verified on staging 2026-10-01): the reviewed-media gate
(app/core/registry_media_authority.py) binds a registry video only when
`video_content_review` holds an approval naming the row's exact file hash,
address and exercise text. Nothing in the codebase could record one: the only
writer of `video_content_review` (scripts/link_exercise_videos.py) cleared it.
0 of 959 verified staging videos could therefore ever bind.

These tests drive the real routes, the real verified-doctor dependency and a
real (in-memory) database, and then hand the stored row to the gate itself.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Query, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  every mapper the User and Doctor relationships name
from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints.registry_video_review import router
from app.core.exception_handler import register_exception_handlers
from app.core.registry_media_authority import (
    exercise_content_fingerprint,
    recorded_review,
    registry_media_candidate_url,
    registry_media_review,
)
from app.db.database import get_db
from app.features.plan_generation.application.candidate_pipeline import bind_media
from app.features.plan_generation.infrastructure.exercise_repo import _row_to_registry
from app.models.audit_log import AuditLog
from app.models.doctor import Doctor
from app.models.doctor_review import DoctorReview
from app.models.exercise_library import ExerciseLibrary
from app.models.user import User
from tests.fixture_schema import create_tables


BASE = "/api/registry/video-reviews"
MEDIA = "https://staging.uzcure.com/media/exercise-videos"
VERIFIED_DOCTOR, UNVERIFIED_DOCTOR = 41, 42
ROLES = {
    VERIFIED_DOCTOR: "doctor",
    UNVERIFIED_DOCTOR: "doctor",
    43: "admin",
    44: "patient",
    45: "nurse",
    46: "clinic_admin",
    47: "caregiver",
}


def sha(char: str) -> str:
    return char * 64


def exercise(
    exercise_id: str,
    *,
    specialty: str,
    region: str,
    conditions: list[str],
    status: str | None = "verified",
    content: str | None = None,
    url: str | None = "",
    active: bool = True,
):
    if url == "":
        url = f"{MEDIA}/{exercise_id}/{exercise_id}.mp4"
    return ExerciseLibrary(
        exercise_id=exercise_id,
        canonical_name=f"{exercise_id} canonical",
        display_name={
            "en": f"{exercise_id} movement",
            "ru": f"{exercise_id} движение",
            "uz": f"{exercise_id} harakat",
            "uz-Latn": f"{exercise_id} harakat",
            "uz-Cyrl": f"{exercise_id} ҳаракат",
        },
        instructions={
            "en": f"Perform {exercise_id} slowly.",
            "ru": f"Выполняйте {exercise_id} медленно.",
            "uz-Latn": f"{exercise_id} ni sekin bajaring.",
            "uz-Cyrl": f"{exercise_id} ни секин бажаринг.",
        },
        specialty=specialty,
        body_region=region,
        category="mobility",
        applicable_conditions=conditions,
        video_status=status,
        video_url=url,
        video_content_sha256=content,
        is_active=active,
        version=1,
    )


ELIGIBLE = ["CARD_E_001", "MSK_C_001", "MSK_D_001", "NEURO_A_001", "NEURO_B_001"]


@pytest.fixture
def world():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    create_tables(engine, (
        User.__table__,
        Doctor.__table__,
        DoctorReview.__table__,
        ExerciseLibrary.__table__,
        AuditLog.__table__,
    ))
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with Session() as db:
        db.add_all(User(id=uid, role=role, is_active=True) for uid, role in ROLES.items())
        db.flush()
        db.add(Doctor(user_id=VERIFIED_DOCTOR, is_verified=True, specialty="neurology"))
        db.add(Doctor(user_id=UNVERIFIED_DOCTOR, is_verified=False, specialty="neurology"))
        db.add_all(
            [
                exercise("NEURO_A_001", specialty="neuro", region="LL", conditions=["stroke"], content=sha("a")),
                exercise("NEURO_B_001", specialty="neuro", region="UL", conditions=["stroke", "tbi"], content=sha("b")),
                exercise("MSK_C_001", specialty="msk", region="KNEE", conditions=["acl"], content=sha("c")),
                exercise("MSK_D_001", specialty="msk", region="KNEE", conditions=["acl"], status="pending_review", content=sha("d")),
                exercise("CARD_E_001", specialty="cardiac", region="CHEST", conditions=["chf"], content=None),
                exercise("GONE_F_001", specialty="neuro", region="LL", conditions=["stroke"], status="unavailable",
                         url="https://myrehabvideos.blob.core.windows.net/exercise-videos/F/F.mp4", content=sha("f")),
                exercise("OFF_G_001", specialty="neuro", region="LL", conditions=["stroke"], content=sha("e"), active=False),
                exercise("NOVID_H_001", specialty="neuro", region="LL", conditions=["stroke"], status="placeholder", url=None),
            ]
        )
        db.commit()

    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(router, prefix=BASE)

    def _db():
        session = Session()
        try:
            yield session
        finally:
            session.close()

    current = {"id": VERIFIED_DOCTOR}
    app.dependency_overrides[get_db] = _db
    # The managed review playback route reads the reviewer's clinic (catalogue principal).
    app.dependency_overrides[get_current_clinic_id] = lambda: 1
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=current["id"], role=ROLES[current["id"]], is_active=True
    )

    def row(exercise_id: str) -> ExerciseLibrary:
        with Session() as db:
            value = db.query(ExerciseLibrary).filter_by(exercise_id=exercise_id).one()
            db.expunge(value)
            return value

    def update(exercise_id: str, **fields):
        with Session() as db:
            value = db.query(ExerciseLibrary).filter_by(exercise_id=exercise_id).one()
            for name, field_value in fields.items():
                setattr(value, name, field_value)
            db.commit()

    def audits():
        with Session() as db:
            return [
                (a.event_type, a.actor_id, a.actor_role, a.resource_type, a.resource_id, a.action, json.loads(a.detail))
                for a in db.query(AuditLog).order_by(AuditLog.id)
            ]

    yield SimpleNamespace(
        client=TestClient(app),
        as_user=lambda uid: current.update(id=uid),
        row=row,
        update=update,
        audits=audits,
    )
    engine.dispose()


def decide(world, exercise_id: str, decision: str, *, reason: str | None = None, revision: str | None = None, **extra):
    if revision is None:
        revision = world.client.get(f"{BASE}/{exercise_id}").json()["revision"]
    body = {"decision": decision, "expected_revision": revision, **extra}
    if reason is not None:
        body["reason"] = reason
    return world.client.post(f"{BASE}/{exercise_id}/decision", json=body)


def deliver(row):
    value = _row_to_registry(row)
    plan, bindings, _ = bind_media(
        {"phases": [{"exercises": [{"exercise_id": value.exercise_id}]}]},
        {value.exercise_id: value},
        target_language="en",
    )
    return plan["phases"][0]["exercises"][0], bindings[0]


def error_code(response) -> str:
    return response.json()["error"]["code"]


# ── permissions ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("user", [UNVERIFIED_DOCTOR, 43, 44, 45, 46, 47])
def test_only_a_verified_doctor_reads_the_queue_or_records_a_decision(world, user):
    world.as_user(user)
    assert world.client.get(BASE).status_code == 403
    assert world.client.get(f"{BASE}/NEURO_A_001").status_code == 403
    response = world.client.post(
        f"{BASE}/NEURO_A_001/decision",
        json={"decision": "approve", "expected_revision": "0" * 32},
    )
    assert response.status_code == 403
    assert world.row("NEURO_A_001").video_content_review is None
    assert world.audits() == []

    world.as_user(VERIFIED_DOCTOR)
    assert world.client.get(BASE).status_code == 200


# ── the gate's contract ──────────────────────────────────────────────────────


def test_an_approval_recorded_here_is_accepted_by_the_reviewed_media_gate(world):
    before = world.row("NEURO_A_001")
    assert registry_media_review(before) is None
    item = world.client.get(f"{BASE}/NEURO_A_001").json()
    assert (item["review_state"], item["reviewable"]) == ("pending", True)

    response = decide(world, "NEURO_A_001", "approve", revision=item["revision"])

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "recorded"
    assert response.json()["item"]["review_state"] == "approved"
    row = world.row("NEURO_A_001")
    review = registry_media_review(row)
    assert review is not None and recorded_review(row.video_content_review)
    assert review["status"] == "approved"
    assert review["reviewed_by"] == str(VERIFIED_DOCTOR)
    assert review["content_sha256"] == row.video_content_sha256 == sha("a")
    assert review["video_url"] == row.video_url
    assert review["exercise_fingerprint"] == exercise_content_fingerprint(row)
    assert row.video_status == "verified" and row.version == 2
    assert registry_media_candidate_url(row) is None
    # The gate accepts the recorded review, yet the raw registry address is never bound: a reviewed
    # video reaches a patient only as a server-admitted managed object (engine 15f304e;
    # tests/unit/test_native_plan_media_binding.py owns that contract).
    exercise_out, binding = deliver(row)
    assert binding["media_state"] == "DOCTOR_MAY_ADD"
    assert binding["reason_code"] == "NATIVE_MEDIA_ADMISSION_UNAVAILABLE"
    assert exercise_out["has_video"] is False and not exercise_out["video_url"]
    assert row.video_url not in json.dumps([exercise_out, binding])
    [audit] = world.audits()
    assert audit[:6] == (
        "registry.video_review.approve", VERIFIED_DOCTOR, "doctor", "exercise_video", "NEURO_A_001", "approve",
    )
    assert audit[6]["content_sha256"] == sha("a")
    assert audit[6]["exercise_fingerprint"] == exercise_content_fingerprint(row)
    assert audit[6]["video_status"] == {"before": "verified", "after": "verified"}


def test_approving_a_pending_review_asset_makes_it_a_verified_reviewed_video(world):
    assert registry_media_review(world.row("MSK_D_001")) is None
    assert decide(world, "MSK_D_001", "approve").status_code == 200
    row = world.row("MSK_D_001")
    assert row.video_status == "verified"
    assert registry_media_review(row) is not None


def test_a_rejection_keeps_the_video_unbound_and_records_why(world):
    for missing in (None, "", "   "):
        response = decide(world, "NEURO_B_001", "reject", reason=missing)
        assert response.status_code == 422
    assert world.row("NEURO_B_001").video_content_review is None

    reason = "The clip shows a seated reach, not the standing exercise."
    response = decide(world, "NEURO_B_001", "reject", reason=f"  {reason}  ")

    assert response.status_code == 200, response.text
    row = world.row("NEURO_B_001")
    assert registry_media_review(row) is None
    assert row.video_content_review["status"] == "rejected"
    assert row.video_content_review["reason"] == reason
    assert row.video_content_review["content_sha256"] == sha("b")
    assert row.video_status == "pending_review"
    assert registry_media_candidate_url(row) is None
    exercise_out, binding = deliver(row)
    assert binding["media_state"] == "DOCTOR_MAY_ADD" and exercise_out["has_video"] is False
    assert "preview_candidate_url" not in binding
    [audit] = world.audits()
    assert audit[0] == "registry.video_review.reject" and audit[6]["reason"] == reason
    assert "NEURO_B_001" not in [i["exercise_id"] for i in world.client.get(BASE).json()["items"]]
    rejected = world.client.get(BASE, params={"state": "rejected"}).json()["items"]
    assert [i["exercise_id"] for i in rejected] == ["NEURO_B_001"]
    assert rejected[0]["decision"]["reason"] == reason


@pytest.mark.parametrize(
    "field,value",
    [
        ("content_sha256", "f" * 64),
        ("exercise_fingerprint", "f" * 64),
        ("video_url", "https://example.invalid/other.mp4"),
        ("reviewed_by", "someone-else"),
        ("status", "approved"),
    ],
)
def test_client_supplied_content_identity_is_refused_and_never_recorded(world, field, value):
    response = decide(world, "NEURO_A_001", "approve", **{field: value})
    assert response.status_code == 422
    assert world.row("NEURO_A_001").video_content_review is None
    assert world.audits() == []


# ── staleness and concurrency ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "change",
    [
        {"instructions": {"en": "A different movement."}},
        {"display_name": {"en": "Renamed movement"}},
        {"canonical_name": "Renamed canonical"},
        {"video_content_sha256": "9" * 64},
        {"video_url": f"{MEDIA}/NEURO_A_001/replacement.mp4"},
    ],
)
def test_changing_the_exercise_text_the_file_or_its_address_reopens_the_review(world, change):
    assert decide(world, "NEURO_A_001", "approve").status_code == 200
    assert registry_media_review(world.row("NEURO_A_001")) is not None

    world.update("NEURO_A_001", **change)

    row = world.row("NEURO_A_001")
    assert registry_media_review(row) is None
    assert registry_media_candidate_url(row) == row.video_url
    item = world.client.get(f"{BASE}/NEURO_A_001").json()
    assert item["review_state"] == "stale"
    assert item["decision"]["status"] == "approved"
    assert "NEURO_A_001" in [i["exercise_id"] for i in world.client.get(BASE).json()["items"]]


def test_a_decision_on_content_the_reviewer_did_not_see_is_refused(world):
    seen = world.client.get(f"{BASE}/NEURO_A_001").json()
    world.update("NEURO_A_001", video_content_sha256="9" * 64)

    response = decide(world, "NEURO_A_001", "approve", revision=seen["revision"])

    assert response.status_code == 409
    assert error_code(response) == "VIDEO_REVIEW_CHANGED"
    [current] = response.json()["error"]["details"]
    assert current["content_sha256"] == "9" * 64 and current["revision"] != seen["revision"]
    assert world.row("NEURO_A_001").video_content_review is None
    assert world.audits() == []


def test_a_decision_recorded_by_another_reviewer_is_not_silently_overwritten(world):
    seen = world.client.get(f"{BASE}/NEURO_A_001").json()
    assert decide(world, "NEURO_A_001", "approve").status_code == 200

    response = decide(world, "NEURO_A_001", "reject", reason="Wrong exercise.", revision=seen["revision"])

    assert response.status_code == 409 and error_code(response) == "VIDEO_REVIEW_CHANGED"
    assert world.row("NEURO_A_001").video_content_review["status"] == "approved"
    # Deciding again on what is now shown is an explicit revision, and is recorded.
    assert decide(world, "NEURO_A_001", "reject", reason="Wrong exercise.").status_code == 200
    assert world.row("NEURO_A_001").video_content_review["status"] == "rejected"
    assert [a[0] for a in world.audits()] == ["registry.video_review.approve", "registry.video_review.reject"]


def test_repeating_the_same_decision_is_idempotent(world):
    revision = world.client.get(f"{BASE}/NEURO_A_001").json()["revision"]
    first = decide(world, "NEURO_A_001", "approve", revision=revision)
    stored = world.row("NEURO_A_001").video_content_review

    again = decide(world, "NEURO_A_001", "approve", revision=revision)

    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json()["status"] == "replayed"
    assert world.row("NEURO_A_001").video_content_review == stored
    assert len(world.audits()) == 1


def test_the_decision_is_taken_under_a_row_lock(world, monkeypatch):
    locks = []
    original = Query.with_for_update

    def recording(self, *args, **kwargs):
        locks.append([d["name"] for d in self.column_descriptions])
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Query, "with_for_update", recording)
    assert decide(world, "NEURO_A_001", "approve").status_code == 200
    assert ["ExerciseLibrary"] in locks


def test_a_video_without_a_recorded_content_hash_cannot_be_decided(world):
    item = world.client.get(f"{BASE}/CARD_E_001").json()
    assert (item["review_state"], item["reviewable"], item["content_sha256"]) == ("hash_missing", False, None)

    response = decide(world, "CARD_E_001", "approve", revision=item["revision"])

    assert response.status_code == 409 and error_code(response) == "VIDEO_REVIEW_HASH_MISSING"
    assert world.row("CARD_E_001").video_content_review is None
    assert world.audits() == []


@pytest.mark.parametrize("exercise_id", ["GONE_F_001", "OFF_G_001", "NOVID_H_001", "NOT_IN_REGISTRY"])
def test_an_exercise_with_no_reviewable_video_is_not_found(world, exercise_id):
    assert world.client.get(f"{BASE}/{exercise_id}").status_code == 404
    response = world.client.post(
        f"{BASE}/{exercise_id}/decision", json={"decision": "approve", "expected_revision": "0" * 32}
    )
    assert response.status_code == 404 and error_code(response) == "VIDEO_REVIEW_NOT_FOUND"


# ── the queue ────────────────────────────────────────────────────────────────


def test_the_queue_lists_available_videos_awaiting_review_with_four_language_content(world):
    body = world.client.get(BASE).json()

    assert [i["exercise_id"] for i in body["items"]] == ELIGIBLE
    assert body["total"] == 5 and body["limit"] == 20 and body["offset"] == 0
    assert body["summary"] == {
        "eligible": 5, "awaiting": 5, "pending": 4, "stale": 0, "hash_missing": 1, "approved": 0, "rejected": 0,
    }
    assert body["facets"] == {
        "specialties": ["cardiac", "msk", "neuro"],
        "body_regions": ["CHEST", "KNEE", "LL", "UL"],
        "conditions": ["acl", "chf", "stroke", "tbi"],
    }
    item = next(i for i in body["items"] if i["exercise_id"] == "NEURO_A_001")
    assert set(item["display_name"]) >= {"en", "ru", "uz-Latn", "uz-Cyrl"}
    assert set(item["instructions"]) >= {"en", "ru", "uz-Latn", "uz-Cyrl"}
    # Never the stored address (still anonymously servable by the static alias):
    # no managed object is admitted for this row, so there is no playback.
    assert item["playback_url"] is None and item["video_url"] is None
    assert item["playback_state"] == "storage_unavailable"
    assert f"{MEDIA}/NEURO_A_001/" not in str(body)
    assert item["content_sha256"] == sha("a")
    assert item["exercise_fingerprint"] == exercise_content_fingerprint(world.row("NEURO_A_001"))
    assert item["decision"] is None and item["video_status"] == "verified"


def test_the_queue_filters_and_paginates(world):
    def ids(**params):
        return [i["exercise_id"] for i in world.client.get(BASE, params=params).json()["items"]]

    assert ids(specialty="neuro") == ["NEURO_A_001", "NEURO_B_001"]
    assert ids(body_region="KNEE") == ["MSK_C_001", "MSK_D_001"]
    assert ids(condition="tbi") == ["NEURO_B_001"]
    assert ids(q="msk_c") == ["MSK_C_001"]
    assert ids(q="NEURO_B_001 движение") == ["NEURO_B_001"]
    assert ids(state="hash_missing") == ["CARD_E_001"]
    pages = [ids(limit=2, offset=offset) for offset in (0, 2, 4)]
    assert pages == [ELIGIBLE[:2], ELIGIBLE[2:4], ELIGIBLE[4:]]
    assert world.client.get(BASE, params={"limit": 2, "offset": 4}).json()["total"] == 5

    assert decide(world, "NEURO_A_001", "approve").status_code == 200
    awaiting = world.client.get(BASE, params={"specialty": "neuro"}).json()
    assert [i["exercise_id"] for i in awaiting["items"]] == ["NEURO_B_001"]
    assert awaiting["summary"]["approved"] == 1 and awaiting["summary"]["awaiting"] == 1
    assert ids(state="approved") == ["NEURO_A_001"]
    assert ids(state="all") == ELIGIBLE

    for params in ({"state": "everything"}, {"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert world.client.get(BASE, params=params).status_code == 422
