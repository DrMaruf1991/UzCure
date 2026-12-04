"""HX CB§9 (edit_history): confirming a demonstration is recorded in the plan's edit history,
and a confirmed demonstration the plan no longer uses is collected by the periodic sweep.

Runs the real media_service preview/confirm path and media_capacity.cleanup_expired_media on
SQLite (fixtures from test_confirmed_plan_media).
"""

from app.features.plan_generation.infrastructure import media_capacity
from app.models.plan_generation_job import PlanGenerationJob
from app.models.plan_generation_media import PlanGenerationMedia
from tests.unit.test_confirmed_plan_media import PATH, SCOPE, confirm, db, opened, preview  # noqa: F401


def test_the_confirmation_is_an_edit_history_entry(db):
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    db.expire_all()
    history = db.get(PlanGenerationJob, SCOPE["job_id"]).result_json["__meta"]["edit_history"]
    assert [entry["revision"] for entry in history] == [1]
    assert history[0]["doctor_id"] == SCOPE["doctor_id"]
    assert any(change["path"].startswith(PATH) and "video" in change["path"] for change in history[0]["changes"])


def test_a_confirmed_demonstration_no_plan_uses_is_collected(db):
    value = preview(db)
    opened(db, value)
    confirm(db, value)
    db.expire_all()
    job = db.get(PlanGenerationJob, SCOPE["job_id"])
    result = dict(job.result_json)
    phases = [dict(p) for p in result["phases"]]
    exercises = [dict(e) for e in phases[0]["exercises"]]
    exercises[0].update(video_url="", has_video=False, media_state="unavailable")
    phases[0]["exercises"] = exercises
    result["phases"] = phases
    job.result_json = result
    db.commit()
    media_capacity.cleanup_expired_media(db)
    assert db.query(PlanGenerationMedia).count() == 0
