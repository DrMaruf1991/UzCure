"""The verifier may tell the doctor a domain the case evidences is missing.

LEDGER LM-8 / W1-f / PL-7, owner decision (ledger/decisions.md, 2026-10-04):
"The verifier may raise a 'domain possibly missing' doctor finding (no
content added)". Call 3 judged only the claims it was handed, so a
rehabilitation domain the case evidenced and the plan never mentioned had no
claim, no verdict and no finding: the omission was invisible.

Call 3 now answers `possibly_missing_domains` (each with the source ids that
evidence it and a one-sentence reason). The server keeps only rows whose ids
belong to this episode, adds NOTHING to the plan, and raises one
DOMAIN_POSSIBLY_MISSING doctor finding per row. Still three logical calls.
"""

from __future__ import annotations

import json

import pytest

from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.application.llm_functions import ARTIFACT_VERIFICATION_SCHEMA
from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _verifier_names(rows):
    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        value["possibly_missing_domains"] = rows(req)
        return value
    return verify


def _source(req):
    payload = json.loads(req.user_message or "{}")
    facts = (payload.get("shared_context") or {}).get("accepted_facts") or payload.get("accepted_facts") or []
    ids = [f.get("source_id") for f in facts if isinstance(f, dict) and f.get("source_id")]
    return ids[0] if ids else "case_history"


def test_the_schema_offers_the_answer():
    assert "possibly_missing_domains" in ARTIFACT_VERIFICATION_SCHEMA["properties"]


def test_a_grounded_possibly_missing_domain_reaches_the_doctor_and_adds_nothing():
    rows = lambda req: [{"domain": "domain alpha", "source_ids": [_source(req)], "reason": "the case documents it"}]  # noqa: E731
    baseline, _ = run(dict(candidate_hooks.HOOKS))
    outcome, provider = run({**candidate_hooks.HOOKS, "verify_complete_artifact": _verifier_names(rows)})
    found = [f for f in outcome.findings if f.get("kind") == "domain_possibly_missing"]
    assert len(found) == 1 and "domain alpha" in found[0]["detail"]
    assert outcome.artifact["plan"] == baseline.artifact["plan"], "no content is added"
    assert sum(1 for c in provider.calls if c.stage == "verify_complete_artifact") == 1
    delivered = to_generation_outcome(outcome, "en").plan.findings
    row = [f for f in delivered if f.code == "DOMAIN_POSSIBLY_MISSING"]
    assert row and row[0].subject == "domain alpha"


def test_an_ungrounded_row_is_dropped():
    rows = lambda req: [{"domain": "domain beta", "source_ids": ["invented-id"], "reason": "r"}]  # noqa: E731
    outcome, _ = run({**candidate_hooks.HOOKS, "verify_complete_artifact": _verifier_names(rows)})
    assert not [f for f in outcome.findings if f.get("kind") == "domain_possibly_missing"]
