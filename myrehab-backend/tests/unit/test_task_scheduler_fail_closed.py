from datetime import date
from unittest.mock import MagicMock, patch

from app.models.daily_task import DailyTask
from app.services.task_scheduler import TaskSchedulerService, get_or_generate_today_tasks


def test_adaptive_adjustments_do_not_invent_clinical_rules():
    db = MagicMock()

    result = TaskSchedulerService(db).apply_adaptive_adjustments(1, 2, date(2026, 8, 17))

    assert result == {"adjusted": 0, "skipped": 0, "progressed": 0, "reason": None}
    db.assert_not_called()


def test_reading_today_tasks_does_not_rewrite_prescription():
    db = MagicMock()
    task = MagicMock(spec=DailyTask)
    task.status = "pending"
    task.ai_adjusted = False
    db.query.return_value.filter.return_value.all.return_value = [task]

    with patch.object(TaskSchedulerService, "apply_adaptive_adjustments") as adjust:
        result = get_or_generate_today_tasks(db, patient_id=1)

    assert result == [task]
    adjust.assert_not_called()
    db.expire_all.assert_not_called()


def test_phase_change_regeneration_joins_callers_transaction():
    db = MagicMock()
    plan = MagicMock(id=9, patient_id=4)
    db.query.return_value.filter.return_value.first.return_value = plan
    db.query.return_value.filter.return_value.delete.return_value = 3
    scheduler = TaskSchedulerService(db)

    with patch.object(scheduler, "_generate_for_plan", return_value=(1, 0)) as generate:
        result = scheduler.regenerate_after_phase_change(9)

    assert result["tasks_deleted"] == 3
    assert result["tasks_created"] == 7
    assert generate.call_count == 7
    assert all(call.kwargs == {"commit": False} for call in generate.call_args_list)
    db.commit.assert_not_called()
    db.flush.assert_called_once()
