"""A plan may only be acted on through the patient it belongs to.

`app/api/endpoints/actions.py` guards the PATIENT correctly — `verify_access`
requires an ACTIVE doctor-patient assignment in the resolved clinic. It then
fetched the plan as `RehabPlan.id == data.plan_id` with no linkage to that
patient at all, on three live write endpoints (/modify, /pause, /resume,
mounted at main.py:821). A verified doctor could pass the guard with one of
their own patients and then rewrite or transition ANY clinic's plan by id:
`duration_weeks`, `current_phase_number`, `plan_text`, `notes` and the status
state machine were all reachable that way.

`app/api/endpoints/service_hub.py` `validate_plan` had no tenant dependency at
all — `db` and `get_current_user` only — while both of its sibling handlers in
the same file use `require_patient_access`. Any authenticated user of any role
could read another clinic's plan validation (safety findings, evidence gaps,
dosing issues) by guessing an integer.

These assert on the route source because the holes were shapes of query, not
values: the endpoints need a live Postgres tenant fixture to exercise, and a
test that needed one would be skipped in exactly the environment where this
regression would be introduced.
"""

from __future__ import annotations

import pathlib
import re

_ROUTES = pathlib.Path(__file__).resolve().parents[2] / "app" / "api" / "endpoints"


def test_actions_never_fetches_a_plan_by_id_alone():
    src = (_ROUTES / "actions.py").read_text(encoding="utf-8")
    bare = re.findall(
        r"query\(RehabPlan\)\s*\.filter\(\s*RehabPlan\.id ==[^)]*\)\.first\(\)", src
    )
    assert not bare, (
        "a plan is fetched by id with no patient linkage; a doctor authorized "
        f"for their own patient could mutate another clinic's plan: {bare}"
    )


def test_actions_binds_every_plan_lookup_to_the_authorized_patient():
    src = (_ROUTES / "actions.py").read_text(encoding="utf-8")
    assert "def plan_for_patient(" in src, "plan_for_patient() helper is missing"
    assert "RehabPlan.patient_id == patient_id" in src, (
        "plan_for_patient must bind the plan to the already-authorized patient"
    )
    assert src.count("plan_for_patient(db,") >= 3, (
        "all three write endpoints (/modify, /pause, /resume) must use it"
    )


def test_validate_plan_is_tenant_scoped():
    src = (_ROUTES / "service_hub.py").read_text(encoding="utf-8")
    # The whole function, up to the next module-level decorator/def — the guard
    # sits AFTER the local import, so a window ending at it misses the point.
    block = re.search(r"def validate_plan\((.*?)(?=\n@router|\n# =====|\ndef )", src, re.S)
    assert block, "validate_plan not found"
    body = block.group(1)
    assert "get_current_clinic_id" in body, (
        "validate_plan has no clinic dependency: any authenticated user of any "
        "role could read another clinic's plan validation by guessing an id"
    )
    assert "assert_patient_access" in body, (
        "validate_plan must assert access to the plan's owning patient"
    )
