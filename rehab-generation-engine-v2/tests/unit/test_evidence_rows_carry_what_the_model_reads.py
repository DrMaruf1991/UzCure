"""The author and the verifier receive every retrieved passage whole, and no
evidence field the model never uses.

LEDGER EV-7 / W3-EV7 (handed over by the provider/evidence wave): 91.0% of the
evidence bytes sent on the live v2 jobs (86.4% on the recorded staging runs)
were never cited. A per-question rank cap is not safe (8 of 23 cited sources
sat at rank 4-8), and a pre-reading call would break the three-call contract,
so every passage the author may cite is still sent whole. What the model never
reads is removed: `url` (the PMID names it), `source`, and `retraction_status`
(the server checks retraction and discloses unchecked sources itself, EV-1).
"""

from __future__ import annotations

import json

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run

_UNREAD = {"url", "source", "retraction_status"}


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def test_every_passage_is_sent_whole_without_unread_fields():
    seen = {}

    def author(req, value):
        seen["author"] = json.loads(req.user_message)["evidence"]
        return candidate_hooks.author(req, value)

    def verify(req, value):
        if req.generation_stage == "verify_complete_artifact":
            seen["verify"] = json.loads(req.user_message)["shared_context"]["evidence"]
        return candidate_hooks.verify(req, value)

    outcome, _ = run({**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": author,
                      "verify_complete_artifact": verify})
    assert outcome.artifact is not None
    assert seen["author"] and seen["verify"]
    for row in seen["author"] + seen["verify"]:
        assert not (_UNREAD & set(row)), sorted(_UNREAD & set(row))
        assert row["passage"] and row["pmid"] and row["evidence_id"] == row["pmid"]
    assert outcome.evidence_pack_size == len(seen["author"]), "no passage is dropped before authoring"
