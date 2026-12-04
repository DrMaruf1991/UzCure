"""ROOT V1: an owner-reviewed library video reaches the patient with the plan approval.

Staging, read-only, 2026-10-11 (myrehab-staging-api-1 / -postgres-1):
959 offerable rows with a current owner_decision content approval, 959 files
present in NATIVE_MEDIA_SOURCE_ROOT, 0 managed_media_objects, 0
exercise_media_registrations, object root empty. Every one was refused
NATIVE_MEDIA_STORAGE_UNAVAILABLE and 0 of 24 exercises in jobs 092c21f0,
8b29f360, bdd24020, 100cedf4 carried a video. Two defects stood in series:

1. nothing compared "reviewed" with "resolvable" (no readiness invariant): the
   registration script existed (61743d5) and was simply never run;
2. even an admitted video stayed DOCTOR_MAY_ADD "awaiting the doctor's
   confirmation": a second, per-exercise doctor action the owner rejected
   (owner media rule 1: approved library video -> patient on plan approval).

Real ORM, real catalogue principal/evaluator, real provisioning and
registration on a disposable SQLite schema (fixtures of
test_owner_approved_video_rights). No network, no paid call.
"""

from __future__ import annotations

import json
import logging

from app.features.plan_generation.application.media_binding import (
    confirmed_media,
    exercise_fingerprint,
    project_media_authority,
)
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter, media_confirmations_from_plan
from tests.unit.test_native_plan_media_binding import MANAGED, PATH, URL, _admitted, _bind, row
from tests.unit.test_owner_approved_video_rights import STAGING, _register, registry  # noqa: F401
from tests.unit.test_catalogue_permissions import catalogue, store  # noqa: F401


def test_reviewed_but_unresolvable_library_videos_are_a_readiness_state_not_a_silent_refusal(registry, caplog):
    from app.features.plan_generation.infrastructure.library_media import library_media_readiness

    db, _ = registry
    with caplog.at_level(logging.ERROR):
        state = _bound_media_readiness(db, (2, 1))
    # OWNER_A and OWNER_B are reviewed and offerable; neither has a managed object (the live state).
    assert state["state"] == "REVIEWED_VIDEOS_UNRESOLVABLE"
    assert (state["reviewed_offerable"], state["resolvable"], state["unresolvable"]) == (3, 0, 3)
    assert state["blocks_generation"] is False
    assert any("LIBRARY_MEDIA_UNRESOLVABLE" in r.getMessage() for r in caplog.records)


def test_the_deploy_step_registers_every_owner_approved_video_and_the_invariant_then_holds(registry):
    from app.features.plan_generation.infrastructure.library_media import library_media_readiness
    from app.scripts.provision_staging_video_rights import provision

    db, store_double = registry
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    report = _register(db, store_double, apply=True)
    assert report.counts() == {"registered": 2}
    # The clinician-reviewed row is not part of the owner's staging decision: it stays
    # visible as unresolvable, never silently.
    state = _bound_media_readiness(db, (2, 1), alert=False)
    assert (state["reviewed_offerable"], state["resolvable"]) == (3, 2)
    assert state["unresolvable_sample"] == ["CLINICIAN"]
    # Idempotent: a second run changes nothing.
    assert _register(db, store_double, apply=True).counts() == {"unchanged": 2}


def _approved_plan():
    plan, ledger, _ = _bind(managed_media={PATH: _admitted()})
    plan["__meta"] = {"safety": {"media_bindings": ledger}}
    return plan, ledger


def test_an_admitted_library_video_is_bound_at_generation_without_a_doctor_question():
    plan, ledger = _approved_plan()
    exercise = plan["phases"][0]["exercises"][0]
    assert exercise["video_url"] == MANAGED and exercise["media_state"] == "available"
    assert ledger[0]["lifecycle"] == "library_bound" and ledger[0]["release"] == "plan_approval"
    assert URL not in json.dumps(plan)
    # No media question is put to the doctor for it.
    assert ledger[0]["media_state"] != "DOCTOR_MAY_ADD"
    assert media_confirmations_from_plan(plan, ledger) == {}


def test_the_plan_approval_publishes_the_library_video_to_the_patient():
    plan, _ = _approved_plan()
    exercise = plan["phases"][0]["exercises"][0]
    writer = SqlPlanWriter(None)
    video_url, _, source = writer._media_for_exercise(plan, PATH, "P3", exercise)
    assert video_url == MANAGED and source == "registry"
    # The current review still names the bound bytes: the approval projection keeps it.
    from app.core.registry_media_authority import registry_media_review

    projected = project_media_authority(plan, {"P3": registry_media_review(row())})
    assert projected["phases"][0]["exercises"][0]["video_url"] == MANAGED


def test_a_withdrawn_review_detaches_the_library_video_before_approval():
    plan, _ = _approved_plan()
    projected = project_media_authority(plan, {})
    exercise = projected["phases"][0]["exercises"][0]
    assert not exercise["video_url"] and exercise["media_state"] == "unavailable"
    assert projected["__meta"]["safety"]["media_bindings"][0]["reason_code"] == "NATIVE_MEDIA_REVIEW_CHANGED"


def test_an_edited_exercise_does_not_carry_a_video_bound_for_other_content():
    plan, _ = _approved_plan()
    exercise = dict(plan["phases"][0]["exercises"][0], reps=99)
    assert exercise_fingerprint(exercise) != plan["__meta"]["safety"]["media_bindings"][0]["bound_exercise_fingerprint"]
    assert not confirmed_media(plan, PATH, exercise)


def _bound_media_readiness(db, principal, **kwargs):
    """The operator command binds the catalogue principal (app/scripts/library_media._bound)."""
    from app.features.plan_generation.infrastructure.library_media import library_media_readiness
    from app.scripts.library_media import _bound

    with _bound(principal):
        return library_media_readiness(db, principal=principal, **kwargs)


def _bound_media_verification(db, principal, **kwargs):
    from app.features.plan_generation.infrastructure.library_media import library_media_verification
    from app.scripts.library_media import _bound

    with _bound(principal):
        return library_media_verification(db, principal=principal, **kwargs)
