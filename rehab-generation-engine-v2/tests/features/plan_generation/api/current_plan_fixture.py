"""Explicit synthetic prerequisites; never wrap a real provider result here."""
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations


def current_plan(**overrides):
    from .review_route_harness import plan
    return current_presentations(plan(**overrides))


def review_fields(client, job_id, *, editing=False):
    """Name the displayed revision; English is explicit for these English fixtures."""
    response = client.get(f"/api/plans/jobs/{job_id}")
    body = response.json() if response.status_code == 200 else {}
    info = (((body.get("result") or {}).get("__meta") or {}).get("presentation") or {})
    fields = {"expected_master_revision": info["master_revision"]} if info.get("master_revision") else {}
    if editing:
        fields["edited_language"] = "en"
    return fields


def edit_fields(result, language="en"):
    """What the shipped web client sends with every edit of `result`.

    rec-web plan-presentation.ts masterEditFields: the language of the view the
    doctor edited (English for these English fixtures) and the master revision
    that view was made from. A result with no master names the language only.
    """
    from app.features.plan_generation.application.presentation_authority import active_contract
    contract = active_contract(result)
    fields = {"edited_language": language}
    if contract is not None:
        fields["expected_master_revision"] = contract[0]["revision"]
    return fields


def master_revision(db, job_id):
    from app.models.plan_generation_job import PlanGenerationJob
    from app.features.plan_generation.application.presentation_authority import active_contract
    return active_contract(db.get(PlanGenerationJob, job_id).result_json)[0]["revision"]


def refresh_presentations(factory, job_id):
    """The doctor's translation refresh after an edit, done with synthetic markers.

    A content edit leaves the other languages STALE for the new master; the web
    app then refreshes them (plan-presentation-refresh) before approving. These
    markers are not translations and never clinical evidence (synthetic_presentations).
    """
    from app.models.plan_generation_job import PlanGenerationJob

    with factory() as db:
        job = db.get(PlanGenerationJob, job_id)
        job.result_json = current_presentations(job.result_json)
        db.commit()
