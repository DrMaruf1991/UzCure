"""A video confirmation writes no prose, so it names no edit language.

The shipped web client confirms a demonstration with
POST /plans/jobs/{id}/media/{asset}/confirm carrying only
{preview_token, exercise_path, expected_patient_id, expected_edit_count}
(rec-web 37c9c7c, apps/web/src/components/uz/exercise-video.tsx:275-280). It
names no `edited_language` and has nothing to name: the doctor wrote no text.

Confirmation binds the video and revises the English master when the plan has
one (media_service.confirm_preview). For a plan stored before the
clinical-master contract it called `refresh_master_after_edit` with no language,
which is how a FIRST master is made, and the first master needs the language of
the prose it is made from. The confirmation was refused "Name the plan language
this edit was made in." and the doctor could not confirm a video on that plan.

The owner of the language requirement is prose provenance. A confirmation
carries none, so it binds the media and leaves the first master to the first
prose edit, which names its language (the web asks for it before that save).
A plan that has a master is revised exactly as before.
"""

from __future__ import annotations

import copy

from app.features.plan_generation.application.presentation_authority import active_contract
from app.models.plan_generation_job import PlanGenerationJob
from tests.features.plan_generation.api.test_approval import _synthetic_plan
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from tests.unit.test_confirmed_plan_media import PATH, SCOPE, confirm, opened, preview
from tests.unit import test_confirmed_plan_media as media_fixture

media_db = media_fixture.db  # the seeded media job, collected by pytest under this name


def _stored(db, result):
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    job.result_json = result
    db.commit()


def _legacy_plan():
    plan = _synthetic_plan()
    plan["__meta"]["safety"] = {"media_bindings": [{"claim_path": PATH, "media_state": "DOCTOR_MAY_ADD"}]}
    assert active_contract(plan) is None
    return plan


def test_a_plan_without_a_master_confirms_a_video_and_gains_no_unproven_master(media_db):
    db = media_db
    _stored(db, _legacy_plan())
    value = preview(db)
    opened(db, value)

    confirmed = confirm(db, value)

    assert confirmed["status"] == "confirmed" and confirmed["edit_count"] == 1
    db.expire_all()
    stored = db.get(PlanGenerationJob, SCOPE["job_id"]).result_json
    assert stored["__meta"]["confirmed_media"][PATH]["asset_id"] == value["asset_id"]
    assert stored["phases"][0]["exercises"][0]["video_url"] == confirmed["video_url"]
    # No master was made from prose whose language nobody named.
    assert active_contract(stored) is None


def test_a_plan_with_a_master_confirms_a_video_into_a_revised_master(media_db):
    db = media_db
    current = current_presentations(_legacy_plan())
    before = copy.deepcopy(active_contract(current)[0])
    _stored(db, current)
    value = preview(db)
    opened(db, value)

    confirmed = confirm(db, value)

    assert confirmed["status"] == "confirmed" and confirmed["edit_count"] == 1
    db.expire_all()
    master, views = active_contract(db.get(PlanGenerationJob, SCOPE["job_id"]).result_json)
    assert master["revision"] != before["revision"]
    assert master["plan"]["phases"][0]["exercises"][0]["video_url"] == confirmed["video_url"]
    # A video address is not presented prose: every language stays current.
    assert views["master_revision"] == master["revision"]
    assert {row["state"] for row in views["presentations"].values()} == {"READY"}
