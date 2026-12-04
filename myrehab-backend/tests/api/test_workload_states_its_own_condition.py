"""The workload row states whether it was observed; the client stops guessing.

REPRODUCTION. `doctor-monitoring-gate.tsx` decides whether a patient was
observed by INFERRING it from the values:

    (avg_pain_7d != null) || (adherence_rate_7d != null && adherence_rate_7d > 0)

That inference is now wrong in the clinically dangerous direction.
`doctor_workload.py:223` returns None when nothing was scheduled and a real
ratio when something was, so `adherence_rate_7d == 0.0` means TASKS WERE
PRESCRIBED AND NONE WERE COMPLETED -- the most non-adherent patient on the
ward. The `> 0` classifies exactly that patient as unobserved, and the screen
prints "Insufficient data to confirm stability" over a real measurement.

A client cannot be expected to reason about which zeros are real. The server
knows, so the server says: `data_state` is emitted on every row, and the
frontend's fallback is deleted in the same change.

These assert the CONTRACT, not an implementation.
"""
from app.api.endpoints import doctor_workload as dw


class TestAZeroIsAMeasurement:
    def test_no_completed_tasks_out_of_some_is_observed(self):
        assert dw.row_data_state(avg_pain_7d=None, adherence_rate_7d=0.0) == "observed", (
            "tasks were prescribed and none completed -- that is the most "
            "non-adherent patient on the ward, not an unmeasured one"
        )

    def test_zero_pain_is_observed(self):
        assert dw.row_data_state(avg_pain_7d=0.0, adherence_rate_7d=None) == "observed"


class TestAbsenceIsStated:
    def test_nothing_measured_at_all_is_not_observed(self):
        assert dw.row_data_state(avg_pain_7d=None, adherence_rate_7d=None) == "no_data_yet"

    def test_either_observation_alone_is_enough(self):
        assert dw.row_data_state(avg_pain_7d=3.0, adherence_rate_7d=None) == "observed"
        assert dw.row_data_state(avg_pain_7d=None, adherence_rate_7d=88.0) == "observed"


class TestTheConditionTravelsOnEveryRow:
    def test_the_response_model_declares_it(self):
        assert "data_state" in dw.PatientRiskScore.model_fields, (
            "every row must state its own condition, not leave the client to infer it"
        )

    def test_the_declared_vocabulary_is_closed(self):
        """A value the client has never seen must be safe, so the set is named."""
        assert dw.DATA_STATES == ("observed", "no_data_yet")
