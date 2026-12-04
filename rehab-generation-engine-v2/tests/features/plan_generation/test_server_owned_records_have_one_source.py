"""Server-owned review records have ONE source of truth: the stored result.

Full suite b7a64ef (2026-10-09): after an edit re-identified a dose finding
(stored 6de34d2e998b), every projection - the doctor's read, approval, the
writer - showed it under its retired id c4dose000001, because make_master had
frozen a copy of `findings` inside the clinical master and each projection
overlaid the master body on the stored result. The module's own contract says
server findings are independent projections; this guards it for every field
named server-owned and every language.
"""

import pytest

from app.features.plan_generation.application.plan_presentations import (
    LANGUAGES, SERVER_OWNED_RESULT_FIELDS, make_master,
)
from app.features.plan_generation.application.presentation_authority import (
    active_contract, master_body, project_presentation,
)
from tests.features.plan_generation.api.current_plan_fixture import current_plan

FINDING = {"finding_id": "c4dose000001", "code": "EXERCISE_DOSE_AWAITING_DOCTOR",
           "claim_path": "phases.0.exercises.0", "message_key": "finding.EXERCISE_DOSE_AWAITING_DOCTOR",
           "detail": "the dose was not stated"}


def test_a_new_master_never_holds_a_server_owned_record():
    master = make_master({"phases": [], "findings": [dict(FINDING)], "verdict": "caution"})
    assert not SERVER_OWNED_RESULT_FIELDS & set(master["plan"])


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_projection_overrides_the_stored_server_record(language):
    result = current_plan(findings=[dict(FINDING)])
    result["findings"][0]["finding_id"] = "6de34d2e998b"  # the server re-identified it
    projected, _ = project_presentation(result, language)
    assert projected["findings"] == result["findings"]


def test_a_master_stored_with_a_frozen_copy_still_reads_the_live_record(monkeypatch):
    """A master written before this fix carries `findings`; it is valid as stored.
    Build one exactly so (the server-owned set empty), then read with the fix."""
    from app.features.plan_generation.application import plan_presentations

    with monkeypatch.context() as old:
        old.setattr(plan_presentations, "SERVER_OWNED_RESULT_FIELDS", frozenset())
        result = current_plan(findings=[dict(FINDING)])
    master, _ = active_contract(result)
    assert master["plan"]["findings"][0]["finding_id"] == "c4dose000001"  # the frozen copy
    result["findings"][0]["finding_id"] = "6de34d2e998b"  # the server re-identified it
    assert master_body(result)["findings"][0]["finding_id"] == "6de34d2e998b"
    for language in LANGUAGES:
        assert project_presentation(result, language)[0]["findings"] == result["findings"]
