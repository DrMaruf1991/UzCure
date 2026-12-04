"""The read's refresh offer is the admission rule itself (independent audit ASTRA-03).

Reproduction (Astra run 4, engine b90074c): start from a generated master with
languages missing; change one English exercise name, then restore it exactly.
The read projects `authority: doctor_edit` while the master revision is again
the signed generation's own. The web offered "Prepare plan translations" from
`authority`; admission refused PRESENTATION_REFRESH_NOT_ALLOWED.

Now `GET /plans/jobs/{id}` states `__meta.presentation.refresh = {eligible,
reason}` computed by the function admission calls
(application/presentation_refresh_eligibility.refresh_refusal). For every state
below the read and the real admission (`enqueue_presentation_refresh`, on the
harness database) agree: the read is eligible exactly when admission admits.
The generated-master prohibition stands (owner: no translation outside the
generation's own calls).
"""

from __future__ import annotations

from copy import deepcopy

import pytest

from app.features.plan_generation.application.presentation_authority import (
    active_contract,
    refresh_master_after_edit,
)
from app.features.plan_generation.domain.errors import DomainError
from tests.features.plan_generation.api import review_route_harness as harness
from tests.features.plan_generation.contract.synthetic_presentations import current_presentations
from tests.features.plan_generation.test_presentation_authority import versioned


def _edited(name: str | None = "Synthetic audit changed name", restore: bool = False) -> dict:
    original = versioned("ru")
    changed = deepcopy(original)
    original_name = original["phases"][0]["exercises"][0]["name"]
    changed["phases"][0]["exercises"][0]["name"] = name
    refresh_master_after_edit(original, changed)
    if not restore:
        return changed
    restored = deepcopy(changed)
    restored["phases"][0]["exercises"][0]["name"] = original_name
    refresh_master_after_edit(changed, restored)
    return restored


def _states():
    return {
        # A generated master with languages missing: held, never refreshed.
        "generated_hold": (versioned("ru"), "succeeded", False, "GENERATED_MASTER"),
        # A doctor's change with languages not current: the one admitted refresh.
        "doctor_changed": (_edited(), "succeeded", True, None),
        # ASTRA-03: the change reversed exactly; the master is the generation's again.
        "edit_then_exact_reversal": (_edited(restore=True), "succeeded", False, "GENERATED_MASTER"),
        # A doctor-edited master whose four languages are all current: nothing to spend on.
        "all_languages_current": (current_presentations(_edited()), "succeeded", False, "PRESENTATIONS_CURRENT"),
        # An approved job is not the current unapproved draft.
        "not_current_draft": (_edited(), "approved", False, "NOT_CURRENT_DRAFT"),
    }


@pytest.fixture
def api(monkeypatch):
    return harness.build(monkeypatch)


@pytest.mark.parametrize("state", sorted(_states()))
def test_the_read_offers_a_refresh_exactly_when_admission_admits_it(api, state):
    client, factory = api
    result, status, eligible, reason = _states()[state]
    job_id = f"refresh-{state}"
    harness.add_job(factory, job_id=job_id, result=result, status=status)

    read = client.get(f"/api/plans/jobs/{job_id}")
    assert read.status_code == 200, read.text
    offer = read.json()["result"]["__meta"]["presentation"]["refresh"]
    assert offer == {"eligible": eligible, "reason": reason}

    from app.features.plan_generation.infrastructure.presentation_refresh import enqueue_presentation_refresh

    revision = active_contract(result)[0]["revision"]
    with factory() as db:
        try:
            operation = enqueue_presentation_refresh(
                db,
                job_id=job_id,
                clinic_id=harness.CLINIC_ID,
                doctor_id=harness.DOCTOR_ID,
                expected_master_revision=revision,
                idempotency_key=f"synthetic-{state}-key",
            )
            admitted = True
            assert operation["status"] == "queued"
        except DomainError as refused:
            admitted = False
            assert refused.code == "PRESENTATION_REFRESH_NOT_ALLOWED"
    assert admitted is eligible


def test_the_reversed_edit_reproduction_states_doctor_edit_but_offers_no_refresh(api):
    client, factory = api
    restored = _edited(restore=True)
    harness.add_job(factory, job_id="reversal", result=restored)
    presentation = client.get("/api/plans/jobs/reversal").json()["result"]["__meta"]["presentation"]
    # The provenance label is unchanged; it is not permission.
    assert presentation["authority"] == "doctor_edit"
    assert presentation["master_revision"] == restored["__meta"]["artifact"]["clinical_master"]["revision"]
    assert presentation["refresh"] == {"eligible": False, "reason": "GENERATED_MASTER"}
