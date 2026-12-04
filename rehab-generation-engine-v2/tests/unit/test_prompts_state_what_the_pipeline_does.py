"""What a prompt tells the model about the pipeline is what the pipeline does.

LEDGER LM-16: the bounded-repair prompt said "no second model verification is
promised by this repair contract" while the pipeline rechecks every repaired
value (4/4 live repair jobs rechecked). A repair model told nobody will check
its patch has no reason to stay inside its support; the sentence was false.

LEDGER N6: the author prompt said "The verifier and bounded repair receive only
evidence cited by the artifact", while `_verifier_evidence` also sends every
passage retrieved for a safety question (up to 24k characters). The author was
told something false about what the adjudicator will see.

LEDGER LM-16 UNDER THE THREE-CALL CONTRACT (owner, 2026-10-09): no repair and
no recheck exist any more. A prompt that still tells the verifier "the bounded
repair adds those ids", or the author that "the verifier and bounded repair
receive" its evidence, describes a call the pipeline never makes: a rejected
claim is withheld for the doctor.

Both are driven through the real CandidatePipeline (bench doubles, no network):
the behaviour is observed on the wire, and the system prompt the model actually
received is checked against it.
"""

from __future__ import annotations

import json

import pytest

from tests.bench import candidate_hooks
from tests.unit.test_candidate_final_plan_contract import run


@pytest.fixture(autouse=True)
def small_fixture(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _system_text(req) -> str:
    return "\n".join(str(block.get("text") or "") for block in req.system)


def test_no_prompt_the_pipeline_sends_promises_a_repair_it_never_makes():
    """Was: the repair prompt says the repair is rechecked, because it was. The
    behaviour now: a refusal VERIFY marks repairable is withheld after exactly
    three calls. The prompts the three calls actually carried must not tell the
    model otherwise."""
    seen: dict[str, str] = {}

    def capture(hook):
        def call(req, value):
            seen[req.generation_stage] = _system_text(req)
            return hook(req, value)
        return call

    def verify(req, value):
        value = candidate_hooks.verify(req, value)
        first = value["verdicts"][0]
        first.update(verdict="UNSUPPORTED", repairable=True, reason_codes=["X"],
                     support_in_context=True, repair_instruction="cite the fact")
        return value

    outcome, provider = run({**candidate_hooks.HOOKS,
                             "assess_patient_context": capture(candidate_hooks.assess),
                             "author_grounded_rehabilitation_plan": capture(candidate_hooks.author),
                             "verify_complete_artifact": capture(verify)})
    # The behaviour: no repair, no recheck; the refused claim is withheld.
    assert [call.stage for call in provider.calls] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    assert not outcome.repair_used and outcome.withheld_paths
    for stage, prompt in seen.items():
        assert "bounded repair" not in prompt.lower(), f"{stage} promises a repair the pipeline never makes"
        assert "re-verified" not in prompt, f"{stage} promises a recheck the pipeline never makes"


def test_the_author_prompt_names_the_safety_passages_the_verifier_also_receives():
    seen: dict[str, object] = {}

    def author(req, value):
        seen["author_system"] = _system_text(req)
        return candidate_hooks.author(req, value)

    def verify(req, value):
        if req.generation_stage == "verify_complete_artifact":
            seen["shared"] = json.loads(req.user_message)["shared_context"]
            seen["claims"] = json.loads(req.user_message)["claims"]
        return candidate_hooks.verify(req, value)

    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        for query in value["evidence_queries"]:
            query["domain"] = "exercise safety"
            # SPEC-X5: the planner's typed answer marks the safety question.
            query["safety_question"] = True
        return value

    run({**candidate_hooks.HOOKS, "assess_patient_context": assess,
         "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify})
    cited = {str((c.get("provenance") or {}).get("pmid") or "") for c in seen["claims"]}
    for claim in seen["claims"]:
        for row in claim.get("support") or []:
            cited.add(str((row.get("provenance") or {}).get("pmid") or ""))
    uncited = [row for row in seen["shared"]["evidence"] if str(row.get("pmid")) not in cited]
    # The behaviour: an uncited safety passage reaches the verifier.
    assert uncited, "the bench case must exercise the safety slice"
    prompt = str(seen["author_system"])
    assert "receive only evidence cited" not in prompt
    assert "safety question" in prompt, "the author prompt must say which uncited passages travel"
