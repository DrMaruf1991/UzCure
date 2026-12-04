"""Unit tests for DailyLog model methods (classify_flare, triggers_alert, etc.)"""
from datetime import date

from app.models.daily_log import DailyLog


def make_log(**kwargs):
    defaults = dict(
        patient_id=1,
        log_date=date.today(),
        pain_score=None,
        something_wrong=False,
        something_wrong_description=None,
        has_swelling=None,
        felt_safe=None,
        fatigue_level=None,
        tasks_assigned=0,
        tasks_completed=0,
        flare_type=None,
    )
    defaults.update(kwargs)
    return DailyLog(**defaults)


# ---------------------------------------------------------------------------
# completion_rate
# ---------------------------------------------------------------------------

def test_completion_rate_zero_assigned():
    log = make_log(tasks_assigned=0, tasks_completed=0)
    assert log.completion_rate == 0.0


def test_completion_rate_full():
    log = make_log(tasks_assigned=4, tasks_completed=4)
    assert log.completion_rate == 100.0


def test_completion_rate_partial():
    log = make_log(tasks_assigned=4, tasks_completed=2)
    assert log.completion_rate == 50.0


# ---------------------------------------------------------------------------
# classify_flare
# ---------------------------------------------------------------------------

def test_classify_flare_fails_closed_without_clinician_policy():
    log = make_log(pain_score=10, something_wrong=True, has_swelling=True, felt_safe=False)

    assert log.classify_flare(baseline_pain=0) == (None, None)


# ---------------------------------------------------------------------------
# triggers_alert
# ---------------------------------------------------------------------------

def test_triggers_alert_something_wrong():
    log = make_log(pain_score=3, something_wrong=True)
    triggered, alert_type = log.triggers_alert()
    assert triggered is True
    assert alert_type == "something_wrong"


def test_triggers_alert_does_not_invent_pain_threshold():
    log = make_log(pain_score=10)
    triggered, alert_type = log.triggers_alert()
    assert triggered is False
    assert alert_type is None


def test_triggers_alert_swelling():
    log = make_log(pain_score=3, has_swelling=True)
    triggered, alert_type = log.triggers_alert()
    assert triggered is True
    assert alert_type == "swelling"


def test_triggers_alert_felt_unsafe():
    log = make_log(pain_score=3, felt_safe=False)
    triggered, alert_type = log.triggers_alert()
    assert triggered is True
    assert alert_type == "felt_unsafe"


def test_triggers_alert_no_trigger():
    log = make_log(pain_score=3)
    triggered, alert_type = log.triggers_alert()
    assert triggered is False
    assert alert_type is None


def test_triggers_alert_no_pain():
    log = make_log(pain_score=None)
    triggered, alert_type = log.triggers_alert()
    assert triggered is False


# ---------------------------------------------------------------------------
# no invented recommended action (RC-029)
# ---------------------------------------------------------------------------

def test_the_day_record_offers_no_recommended_action():
    """`get_recommended_action()` answered `clinician_notify: False` without any
    record of what happened; it is gone, so nothing can serve it. A check-in's
    review and notice state are the durable `DailyLogReview` rows."""
    log = make_log(flare_type="adverse")
    assert not hasattr(log, "get_recommended_action")
