"""No character-counting script detector removes plan content (root 4.3, principle P6).

`candidate_pipeline` ran `wrong_script_leaves` (a Cyrillic-range ratio,
infrastructure/language_check.py) over the authored plan twice: it injected a
server-made LANGUAGE_MEANING_ERROR "verdict" for each leaf it scored as the
wrong script (no verifier said so), and after verification it withheld every
such leaf as `language:WRONG_OUTPUT_SCRIPT` (f95ee6f :3811-3825). Executed by
the advisor: a uz-cyrl or ru plan lost a whole exercise (English instructions)
and a safety alert ("Warfarin: INR monitoring per NICE NG196 guideline,
Apixaban interaction"); an en/uz plan lost an alert written in Cyrillic. In
the English-master run (`target_language` forced "en") every alert quoting the
patient's Cyrillic words was a candidate for deletion from the master itself.

P6: language is recognised by the LLM reading the case, never by a keyword or
regex detector. Language correctness is VERIFY's per-language judgement (its
`presentation_fidelity` of every presented translation): a presentation VERIFY
did not accept is not READY, and the English master stays complete.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

LATIN_ALERT = "Warfarin: INR monitoring per NICE NG196 guideline, Apixaban interaction"
CYRILLIC_ALERT = "Бемор: «тиззам шишса, машқни тўхтатаман»"
ENGLISH_GOAL = "Stand with support and shift weight slowly from one leg to the other."


def _author(req, value):
    value = candidate_hooks.author(req, value)
    plan = value["plan"]
    plan["safety_alerts"] = [
        {"alert": LATIN_ALERT, "detail": LATIN_ALERT},
        {"alert": CYRILLIC_ALERT, "detail": CYRILLIC_ALERT},
    ]
    plan["phases"][0]["goal"] = ENGLISH_GOAL
    # The exercise's English note: the advisor's executed case withheld the WHOLE
    # exercise of a uz-Cyrl / ru plan for one such leaf.
    plan["phases"][0]["exercises"][0]["notes"] = ENGLISH_GOAL
    return value


def _run(requested: str, master: bool):
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _author})

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    return asyncio.run(pipe.run(
        case_text="Adult after right knee surgery. Walking with a frame and clinically stable. No pain at rest.",
        target_language=requested, source_ids=["case_history"],
        presentation_contract_version="clinical_master/1" if master else None,
    ))


CASES = [(lang, master) for lang in ("en", "ru", "uz", "uz-cyrl") for master in (True, False)]


@pytest.mark.parametrize("requested,master", CASES, ids=[f"{lang}-{'master' if m else 'legacy'}" for lang, m in CASES])
def test_no_leaf_is_withheld_or_refused_for_its_script(monkeypatch, requested, master):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome = _run(requested, master)
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure)
    assert "language:WRONG_OUTPUT_SCRIPT" not in set(outcome.withheld_reasons.values()), outcome.withheld_reasons
    assert not [f for f in outcome.findings if f.get("kind") == "wrong_output_script_withheld"]
    plan = (outcome.artifact.get("clinical_master") or {}).get("plan") or outcome.artifact["plan"]
    assert [row["alert"] for row in plan["safety_alerts"]] == [LATIN_ALERT, CYRILLIC_ALERT]
    assert plan["phases"][0]["goal"] == ENGLISH_GOAL
    assert plan["phases"][0]["exercises"] and plan["phases"][0]["exercises"][0]["notes"] == ENGLISH_GOAL
    assert not [p for p in outcome.withheld_paths if p.startswith("phases.0.exercises.0")]


def test_the_server_never_writes_a_verdict_the_verifier_did_not_give(monkeypatch):
    """No SERVER_SCRIPT_CHECK row: every verdict on the record is the verifier's own."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    outcome = _run("uz-cyrl", master=False)
    rows = [row for row in (outcome.artifact or {}).get("verdicts") or [] if isinstance(row, dict)]
    rows += [row for row in getattr(outcome, "verification_issues", None) or [] if isinstance(row, dict)]
    assert not [row for row in rows if "SERVER_SCRIPT_CHECK" in (row.get("reason_codes") or [])]


def test_a_presentation_the_verifier_did_not_accept_is_not_ready_and_the_master_stays_complete(monkeypatch):
    """Fail closed WITHOUT deleting clinical content: VERIFY refuses the Russian
    translation of the Cyrillic-quoting alert; the ru presentation is not READY
    (no text presented), the English master keeps every row."""
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    original = candidate_hooks.HOOKS["verify_complete_artifact"]

    def verify(req, value):
        value = original(req, value)
        for row in value.get("presentation_fidelity") or []:
            if "ru" in row:
                row["ru"] = False
        return value

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "author_grounded_rehabilitation_plan": _author,
                                           "verify_complete_artifact": verify})

    async def no_sleep(_):
        pass

    pipe = CandidatePipeline(
        llm=CandidateRecoveryProvider(provider, sleep=no_sleep),
        evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench",
    )
    outcome = asyncio.run(pipe.run(
        case_text="Adult after right knee surgery. Walking with a frame and clinically stable. No pain at rest.",
        target_language="ru", source_ids=["case_history"], presentation_contract_version="clinical_master/1",
    ))
    # Exactly the three calls (owner rule, release 7a1dd68): no translation, refresh or check call
    # is bought for the refused presentation.
    assert [call.stage for call in provider.calls] == [
        "assess_patient_context", "author_grounded_rehabilitation_plan", "verify_complete_artifact"]
    views = outcome.artifact["plan_presentations"]["presentations"]
    assert views["ru"]["state"] != "READY" and not views["ru"].get("text_by_path")
    master = outcome.artifact["clinical_master"]["plan"]
    assert [row["alert"] for row in master["safety_alerts"]] == [LATIN_ALERT, CYRILLIC_ALERT]
    assert master["phases"][0]["goal"] == ENGLISH_GOAL
