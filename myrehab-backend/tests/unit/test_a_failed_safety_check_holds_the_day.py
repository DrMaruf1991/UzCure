"""A safety check that cannot run HOLDS the day; it never releases exercises.

PlanSlicer.get_execution_hold reads yesterday's pain and every unreviewed red flag
before today's tasks are released. Any exception in that read was logged at DEBUG
(never shown in production) and the method returned {"hold": False}: a patient whose
pain had crossed their plan threshold got their exercises as if nothing were known.
Owner rule: fail closed.
"""

from types import SimpleNamespace

from app.services.plan_slicer import PlanSlicer


class _BrokenSession:
    def query(self, *_args, **_kwargs):
        raise RuntimeError("database read failed")


def test_an_unreadable_safety_state_holds_the_day_with_a_structured_reason():
    slicer = PlanSlicer(_BrokenSession())
    result = slicer.get_execution_hold(patient_id=7, plan=SimpleNamespace(id=11))
    assert result["hold"] is True
    assert [alert["type"] for alert in result["alerts"]] == ["safety_check_unavailable"]
    assert result["alerts"][0]["severity"] == "RED"
    # Legacy English for existing (mobile) clients; it must not claim a cause it does not know.
    assert result["reason"] and "pain" not in result["reason"].lower()


def test_the_failure_is_logged_at_error_not_hidden(caplog):
    caplog.set_level("DEBUG")
    PlanSlicer(_BrokenSession()).get_execution_hold(patient_id=7, plan=SimpleNamespace(id=11))
    assert any(record.levelname == "ERROR" and "safety" in record.getMessage().lower() for record in caplog.records)
