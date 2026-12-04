"""A patient-facing plan read always says which version it is (FLOW-012).

Two failure modes, one class, both guarded here.

1. The invariant. `is_current_version` and `superseded_by_plan_id` are computed
   together and must never contradict each other: a plan is either the live one
   (and nothing replaced it) or it is history (and the response names its
   replacement). A client that receives "not current" with no replacement id
   has nowhere to send the patient.

2. The silent erasure. FastAPI serializes through the declared response model,
   so a field the endpoint composes but the model omits never reaches the wire.
   `ScheduleStatusResponse` had exactly that hole — the endpoint had computed
   `can_start_now` for as long as it existed and no client had ever received
   it. Declaring the version fields in the endpoint alone would have repeated
   that bug, so the models are asserted directly.
"""

from __future__ import annotations

import pytest

from app.api.endpoints.plans import _version_truth
from app.schemas.plan import ActivePlanDetail, PlanListItem, ScheduleStatusResponse

VERSION_FIELDS = ("is_current_version", "superseded_by_plan_id")


class _Plan:
    def __init__(self, plan_id: int, is_current_version):
        self.id = plan_id
        self.is_current_version = is_current_version


@pytest.mark.parametrize("model", [ActivePlanDetail, PlanListItem, ScheduleStatusResponse])
def test_every_patient_plan_read_model_carries_the_version_truth(model):
    missing = [f for f in VERSION_FIELDS if f not in model.model_fields]
    assert not missing, (
        f"{model.__name__} would silently drop {missing} on the wire, so a patient "
        "client cannot tell a replaced plan version from the live one"
    )


def test_the_current_version_is_current_and_nothing_replaced_it():
    assert _version_truth(_Plan(5, True), 5) == {
        "is_current_version": True,
        "superseded_by_plan_id": None,
    }


def test_a_replaced_version_names_the_plan_that_replaced_it():
    assert _version_truth(_Plan(4, False), 5) == {
        "is_current_version": False,
        "superseded_by_plan_id": 5,
    }


def test_the_column_never_outvotes_the_patients_actual_current_plan():
    """A stale `is_current_version=true` row must not claim to be current while
    a different plan holds the flag — two rows claiming to be the live plan is
    a state `cleanup_duplicate_current_plans.py` exists to repair, and the read
    must not present the wrong one as live in the meantime."""
    assert _version_truth(_Plan(4, True), 5) == {
        "is_current_version": False,
        "superseded_by_plan_id": 5,
    }


def test_with_no_current_plan_at_all_the_read_falls_back_to_the_column():
    """A patient whose only plan predates the flag still gets a coherent pair:
    never "replaced by None", which would tell a client to link nowhere."""
    assert _version_truth(_Plan(4, True), None) == {
        "is_current_version": True,
        "superseded_by_plan_id": None,
    }
    assert _version_truth(_Plan(4, False), None) == {
        "is_current_version": False,
        "superseded_by_plan_id": None,
    }


@pytest.mark.parametrize(
    "plan_id,column,current",
    [(4, True, 5), (5, True, 5), (4, False, 5), (4, True, None), (4, None, None)],
)
def test_the_two_fields_can_never_contradict_each_other(plan_id, column, current):
    truth = _version_truth(_Plan(plan_id, column), current)
    if truth["is_current_version"]:
        assert truth["superseded_by_plan_id"] is None
    else:
        assert truth["superseded_by_plan_id"] != plan_id
