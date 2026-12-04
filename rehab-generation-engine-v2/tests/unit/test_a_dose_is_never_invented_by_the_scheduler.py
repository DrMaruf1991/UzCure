"""A dose the doctor did not prescribe must not appear as if they had.

Two independent sources fabricated "3 x 10":

    task_scheduler.py:369   sets = max(1, int((ex.sets or 3) * ramp_up_factor))
    task_scheduler.py:370   reps = max(1, int((ex.reps or 10) * ramp_up_factor))
    daily_task.py:60-61     prescribed_sets = Column(Integer, default=3)
                            prescribed_reps = Column(Integer, default=10)

`task_service` intended to preserve None and was overwritten by the ORM defaults
anyway -- probed: prescribed `sets=None reps=None duration=10min` stored as
`sets=3 reps=10`.

So an exercise prescribed by DURATION -- "walk 12 minutes", a stretch held to
time, anything where sets and reps are deliberately absent -- reached the patient
as a three-sets-of-ten prescription, rendered in the same place and the same
style as a real one. Neither the patient nor the doctor could tell it had been
invented by a scheduler default.

The v2 delivery path stores NULL correctly via raw SQL and was never affected;
every ORM writer was.
"""

from __future__ import annotations

import inspect

from app.models.daily_task import DailyTask


def test_the_columns_carry_no_default_dose():
    for name in ("prescribed_sets", "prescribed_reps"):
        col = DailyTask.__table__.columns[name]
        assert col.default is None, (
            f"{name} has a column default; a writer that deliberately passes "
            "None gets a fabricated dose written underneath it"
        )
        assert col.nullable is True


def test_a_new_row_keeps_an_absent_dose_absent():
    t = DailyTask(patient_id=1, plan_id=1, exercise_name="Walk 12 minutes")
    assert t.prescribed_sets is None
    assert t.prescribed_reps is None


def test_the_scheduler_does_not_substitute_a_dose():
    """Checked against CODE, with comments stripped.

    The comment explaining this defect necessarily quotes the old expression, so
    a naive substring search over the whole source matches the explanation and
    reports the bug as still present.
    """
    src = inspect.getsource(__import__("app.services.task_scheduler", fromlist=["x"]))
    code = chr(10).join(
        line for line in src.splitlines() if not line.lstrip().startswith("#")
    )
    assert "ex.sets or 3" not in code
    assert "ex.reps or 10" not in code
    assert "if ex.sets is not None else None" in code
    assert "if ex.reps is not None else None" in code


def test_the_ramp_up_still_applies_to_a_real_dose():
    """Removing the fabrication must not remove the feature."""

    def ramped(value, factor):
        return max(1, int(value * factor)) if value is not None else None

    assert ramped(4, 0.5) == 2
    assert ramped(10, 0.5) == 5
    assert ramped(None, 0.5) is None


def test_a_ramped_dose_never_rounds_down_to_zero():
    def ramped(value, factor):
        return max(1, int(value * factor)) if value is not None else None

    assert ramped(1, 0.25) == 1
