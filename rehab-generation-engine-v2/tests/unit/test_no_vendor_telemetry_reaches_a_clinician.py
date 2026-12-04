"""Model names, token counts and dollar cost are not clinical information.

`GET /plans/jobs/{id}` returns the generated plan as `result`, and the doctor's
screen polls it every two seconds. `__meta` is nested inside that very object —
so `model`, `provider`, `input_tokens`, `output_tokens` and
`estimated_cost_usd` were rendered beside a patient's exercises. The patient's
own plan page went further and printed "Generation provider" and "Model
version" as provenance facts.

The canonical spec bars exactly this from a clinician-facing surface, and cost
per generation is commercial data a clinician has no use for and no business
seeing on a patient's plan. What a patient actually needs from provenance —
that a clinician approved it, which version, and when — is unaffected.

Nothing is lost operationally: `spend_ledger` and the cost jobs read these
values from the database, and `stage_usage` still carries per-stage attribution.
"""

from __future__ import annotations

import pathlib

import pytest

_ROUTES = (
    pathlib.Path(__file__).resolve().parents[2]
    / "app" / "features" / "plan_generation" / "api" / "routes.py"
).read_text(encoding="utf-8")

# The frontend is a sibling checkout, not a dependency: absent from a git
# worktree and from CI jobs that clone this repo alone. Reading it at import
# time turned that into `Interrupted: 1 error during collection`, which aborts
# the WHOLE run -- a full suite once looked like it had a single failure when
# in fact nothing had executed. Skip when it is not there.
_PATIENT_PLAN_PATH = (
    pathlib.Path(__file__).resolve().parents[3]
    / "myrehab-frontend" / "apps" / "web" / "src" / "components" / "uz" / "patient-plan.tsx"
)
if not _PATIENT_PLAN_PATH.is_file():
    pytest.skip(
        f"frontend checkout not present at {_PATIENT_PLAN_PATH}; "
        "cross-component contract unverifiable",
        allow_module_level=True,
    )
_PATIENT_PLAN = _PATIENT_PLAN_PATH.read_text(encoding="utf-8")


@pytest.mark.parametrize("canonical", [False, True])
def test_the_doctor_result_is_filtered_before_it_is_returned(monkeypatch, canonical):
    from tests.features.plan_generation.api.review_route_harness import build, add_job, plan
    from tests.features.plan_generation.test_presentation_authority import versioned
    from app.models.plan_generation_job import PlanGenerationJob

    client, factory = build(monkeypatch)
    result = versioned("en") if canonical else plan()
    telemetry = {"model": "private-model", "provider": "private-provider",
                 "estimated_cost_usd": 0.17, "input_tokens": 99, "output_tokens": 51}
    result["__meta"].update(telemetry)
    add_job(factory, job_id="filtered-result", result=result)
    response = client.get("/api/plans/jobs/filtered-result?language=en")
    assert response.status_code == 200, response.text
    exposed = response.json()["result"]
    assert exposed is not None
    assert not set(telemetry).intersection(exposed["__meta"])
    assert exposed["__meta"]["safety"]["pipeline"] == "three-layer"
    assert exposed["phases"][0]["exercises"][0]["name"] == "Seated knee extension"
    with factory() as db:
        stored = db.get(PlanGenerationJob, "filtered-result").result_json
        assert all(stored["__meta"][key] == value for key, value in telemetry.items())


def test_commercial_and_vendor_keys_are_stripped():
    for key in ("model", "provider", "estimated_cost_usd", "input_tokens", "output_tokens"):
        assert f'"{key}",' in _ROUTES, f"{key} must be in the operator-only set"


def test_clinical_meta_survives_the_filter():
    """__meta.safety feeds the doctor's safety screen; dropping it broke that once."""
    assert "_META_OPERATOR_ONLY" in _ROUTES
    assert '"safety"' not in _ROUTES.split("_META_OPERATOR_ONLY")[1].split(")")[0], (
        "safety carries red flags, allergy hits, clamps and contraindications "
        "and must never be stripped"
    )


def test_the_patient_page_does_not_print_the_vendor():
    assert 'label: t("ptPlanProvider"' not in _PATIENT_PLAN, (
        "a patient has no use for the provider name and it invites a judgement "
        "about their care based on a vendor"
    )
    assert 'label: t("ptPlanModelVersion"' not in _PATIENT_PLAN


def test_the_provenance_a_patient_needs_is_still_shown():
    """Approval, version and date are the facts that matter to them."""
    for kept in ('t("ptPlanApproval"', 't("ptPlanVersion"', 't("ptPlanApprovedAt"'):
        assert kept in _PATIENT_PLAN, f"{kept} must remain"
