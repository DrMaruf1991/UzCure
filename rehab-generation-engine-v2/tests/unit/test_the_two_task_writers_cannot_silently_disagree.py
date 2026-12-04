"""Two writers create a patient's daily task. They must not diverge unnoticed.

`SqlPlanWriter._materialize_phase1_tasks_from_db` creates the first 28 days at
delivery; `TaskSchedulerService` creates every day after that. They write the
same table from the same `plan_exercises` row -- and they wrote DIFFERENT
columns, so the identical exercise on the identical plan carried no instruction
and no contraindications for four weeks and then acquired both on day 29.

Fixing the four fields one at a time is symptom work: nothing stopped a fifth
appearing. This asserts the invariant instead -- the two writers must agree on
every clinical field, and any deliberate difference must be named here with its
reason. A new column added to one writer and not the other fails this test.
"""

from __future__ import annotations

import inspect
import re

# Deliberate, documented differences. Anything not on this list must match.
#
# MEDIA IS NOT SNAPSHOTTED AT DELIVERY, ON PURPOSE. Copying a URL onto a task
# row freezes it for up to 28 days: stale when the doctor replaces the media,
# and stripped of the storage SAS the reader re-attaches per request.
#
# The scheduler DOES snapshot it, and `plan_slicer._serialize_task` reads the
# column verbatim with no read-time resolution -- so the delivery writer's
# stated design is not implemented on the read side. That is a real open
# contradiction, recorded here rather than hidden: closing it means teaching the
# reader to resolve media from provenance, not teaching delivery to freeze it.
_DELIBERATE = {
    "exercise_video_url",
    "exercise_thumbnail_url",
    "video_source",
    "video_evidence_level",
}


def _delivery_fields() -> set[str]:
    from app.features.plan_generation.infrastructure import plan_writer

    src = inspect.getsource(plan_writer)
    start = src.index("INSERT INTO daily_tasks")
    sql = src[start : src.index('"""', start)]
    cols = sql[sql.index("(") : sql.index("VALUES")]
    return {c.strip() for c in re.split(r"[(),\n]", cols) if c.strip().isidentifier()}


def _scheduler_fields() -> set[str]:
    from app.services import task_scheduler

    src = inspect.getsource(task_scheduler)
    start = src.index("DailyTask(")
    block = src[start : src.index("\n\n", start)]
    return set(re.findall(r"^\s*(\w+)=", block, re.MULTILINE))


_IGNORED = {"created_at", "updated_at", "status", "patient_id", "clinic_id",
            "plan_id", "plan_exercise_id", "scheduled_date"}


def test_the_scheduler_writes_nothing_clinical_the_delivery_writer_omits():
    missing = (_scheduler_fields() - _delivery_fields()) - _DELIBERATE - _IGNORED
    assert not missing, (
        "the ongoing scheduler puts these on the patient's task and the delivery "
        f"writer does not, so the first 28 days differ from day 29: {sorted(missing)}"
    )


def test_every_deliberate_difference_is_still_a_real_difference():
    """If a difference gets closed, it must leave this list -- otherwise the
    exemption silently starts covering something new."""
    stale = _DELIBERATE & _delivery_fields()
    assert not stale, (
        f"{sorted(stale)} is now written by both writers; remove it from the "
        "deliberate-difference list so the exemption cannot drift"
    )


def test_the_clinical_fields_that_matter_are_on_both():
    for field in ("exercise_description", "precautions", "contraindications",
                  "stop_if_pain_exceeds", "prescribed_hold_seconds"):
        assert field in _delivery_fields(), f"{field} missing from delivery"
        assert field in _scheduler_fields(), f"{field} missing from the scheduler"
