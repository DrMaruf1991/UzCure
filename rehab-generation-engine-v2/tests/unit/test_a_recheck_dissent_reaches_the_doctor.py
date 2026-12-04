"""A verifier's refusal reaches the doctor as a finding, never discarded (LM-10).

Was: a second verifier's dissent on unchanged content is shown. Live on staging
(job 9165eaad, 2026-10-04): after a bounded repair, the independent recheck
judged an unchanged neighbour UNSUPPORTED; the dissent survived only in an
operator gate and the plan carried 0 findings, so content one of two verifier
calls refused reached the doctor as plainly verified.

Under the three-call contract (owner, 2026-10-09) there is one verifier call and
no recheck, so there is no second opinion to dissent; the guarantee keeps its
contract form: EVERY VERIFY rejection reaches the doctor as a finding naming the
item, and the verified content beside it stays. The `verification_dissent` copy
is still served in all four languages for findings recorded before the change.
No provider is called.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application.candidate_runner import c4_findings
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run
from tests.unit.test_recheck_keeps_unchanged_verified_neighbours import REFUSED, VERIFIED, _hooks


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


# The doctor-facing findings a verification outcome produces (registry data
# findings, such as unrecorded precautions, name items for other reasons).
VERIFICATION_KINDS = {"unverified_claims_withheld", "exercise_awaiting_doctor",
                      "verifier_omitted_claim", "verification_dissent"}


def _naming(outcome, path):
    return [f for f in outcome.findings
            if path in (f.get("paths") or []) and f.get("kind") in VERIFICATION_KINDS]


@pytest.mark.parametrize("verdict", ["UNSUPPORTED", "INSUFFICIENT_INFORMATION", "NOT_APPLICABLE", "CONTRADICTED"])
def test_a_verifier_rejection_reaches_the_doctor_as_a_finding_and_the_verified_content_stays(verdict):
    hooks, _ = _hooks(verdict)
    outcome, _ = run(hooks)
    assert outcome.disposition == "PROCEED"
    rows = _naming(outcome, REFUSED)
    assert rows, "the verifier's refusal reached nobody"
    assert {row["kind"] for row in rows} & {"unverified_claims_withheld", "exercise_awaiting_doctor"}
    assert VERIFIED not in set(outcome.withheld_paths), "verified content is kept"
    assert not _naming(outcome, VERIFIED)
    assert len(outcome.logical_stages) == 3


def test_an_unanswered_item_reaches_the_doctor_too():
    """VERIFY left the item unanswered: that silence is named, never read as support."""
    hooks, _ = _hooks(None)
    outcome, _ = run(hooks)
    kinds = {row["kind"] for row in _naming(outcome, REFUSED)}
    assert "verifier_omitted_claim" in kinds


def test_a_verifier_that_agrees_raises_no_finding():
    hooks, _ = _hooks("SUPPORTED")
    outcome, _ = run(hooks)
    assert not _naming(outcome, REFUSED) and not _naming(outcome, VERIFIED)


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_the_dissent_finding_has_server_copy_in_every_plan_language(language):
    rows = c4_findings(
        [{"kind": "verification_dissent", "detail": "x", "paths": [REFUSED], "subjects": {}}],
        language,
    )
    assert rows[0].code == "VERIFICATION_DISSENT"
    assert rows[0].message_key == "finding.VERIFICATION_DISSENT"
    assert rows[0].detail and rows[0].detail != "x"
