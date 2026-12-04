"""Every verification finding names the item it is about, and each item is decided once.

STAGING JOB e7df28f5 (uz-Cyrl case, build be72c7bf, 2026-09-25). The plan screen
showed three identical cards, "Ҳолатдан олинган иқтибос манба матнининг аниқ
ифодасига мослаштирилди", one per realigned quotation (facts[23], [31], [35]),
and two more cards for the single fact facts[37] (its quotation did not match,
so it was not admitted). The doctor had to decide five times without being able
to tell which fact any decision was about.

THE ROOT, traced through the data. `CandidatePipeline.run` raised each finding
with the item's address only (`paths`: ``facts[23].source_quote``), while the
item's own words were in hand (`assessment["facts"]`). `c4_findings` fanned the
finding into one row per path, identified by code AND path, so one fact named
by two checks became two rows. `PlanFinding` had no field for the item's words,
and the delivered plan carries no fact list, so nothing downstream could ever
name the item again: the fact list is re-indexed when a fact is dropped.

These tests run the real pipeline offline (fixture provider, the real quote
validation, alignment and drop), with a layer-1 answer shaped like e7df28f5's,
and read the findings exactly as the job stores them.
"""

from __future__ import annotations

import asyncio

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.candidate_recovery import CandidateRecoveryProvider
from app.features.plan_generation.application.candidate_runner import to_generation_outcome
from app.features.plan_generation.infrastructure import fixture_provider as fp
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchExerciseRepo, bench_pool

SENTENCES = [
    "Бемор 62 ёшда, чап ярим шарда ишемик инсультдан кейин 5 ҳафта ўтган.",
    "Ўнг оёқ панжаси юришда ерга илинади ва бемор тез-тез қоқилади.",
    "Уйда бир марта ҳаммомдан чиқаётганда йиқилган, жароҳат олмаган.",
    "Кардиолог машқ пайтида юрак уриш тезлиги 120 дан ошмаслигини ёзган.",
]
CASE = " ".join(SENTENCES)
# A clause the case never says: its quotation cannot be matched or aligned.
INVENTED = "Бемор кечаси ҳансираб уйғонади ва кўкракда босим сезади."


def _drop_word(sentence: str) -> str:
    """A near-verbatim quotation, as a model writes it: one word missing."""
    words = sentence.split(" ")
    return " ".join(words[:2] + words[3:])


# Fact category codes (fact_categories.py); `field` is the classified
# sub-field the privacy quarantine keys on.
def _fact(value: str, quote: str, category: str = "past_problem", field: str = "history") -> dict:
    return {
        "category": category,
        "field": field,
        "value": value,
        "source_id": "case_history",
        "source_quote": quote,
        "presence": "present",
        "temporality": "current",
        "certainty": "confirmed",
        "reporter": "unknown",
        "laterality": "unknown",
    }


def _assess_like_e7df28f5(original):
    def answer(req, value):
        out = original(req, value)
        out["facts"] = [
            _fact("stroke five weeks ago", SENTENCES[0], "index_condition", "diagnosis"),  # verbatim
            _fact("foot catches when walking", _drop_word(SENTENCES[1])),  # realigned
            _fact("one fall at home", _drop_word(SENTENCES[2])),  # realigned
            _fact("exercise heart-rate ceiling", SENTENCES[3]),  # verbatim
            _fact("night breathlessness", INVENTED),  # not admitted
        ]
        return out

    return answer


@pytest.fixture
def findings(monkeypatch):
    original = fp._CANDIDATE_ANSWERS["assess_patient_context"]
    monkeypatch.setitem(
        fp._CANDIDATE_ANSWERS, "assess_patient_context", _assess_like_e7df28f5(original)
    )

    async def no_sleep(_):
        pass

    pipeline = CandidatePipeline(
        llm=CandidateRecoveryProvider(fp.FixtureLLMProvider(), sleep=no_sleep),
        evidence_retriever=fp.FixtureEvidenceRetriever(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
        provider_name="bench",
    )
    outcome = asyncio.run(
        pipeline.run(case_text=CASE, target_language="uz-cyrl", source_ids=["case_history"])
    )
    assert outcome.disposition == "PROCEED", outcome.findings[-3:]
    plan = to_generation_outcome(outcome, "uz-cyrl").plan
    # Exactly what the job stores in result.findings and the screen reads.
    return [row.model_dump() for row in plan.findings]


def _fact_rows(rows):
    return [row for row in rows if str(row.get("claim_path") or "").startswith("facts[")]


def test_the_reproduction_raises_the_findings_e7df28f5_raised(findings):
    codes = sorted(row["code"] for row in _fact_rows(findings))
    assert "FACT_SOURCE_QUOTE_ALIGNED" in codes, codes
    assert {"FACT_SOURCE_QUOTE_INVALID", "UNVERIFIABLE_FACTS_WITHHELD"} & set(codes), codes


def test_one_fact_is_one_decision(findings):
    """REWRITTEN 2026-10-11 (roots G-A and FIT-4). The doctor is still never asked
    twice about one fact: no fact finding is a decision (gate `record`, domain/
    review_gate). The engine's REMOVAL of the fact is its own row beside the check
    that caused it (it was folded away: staging hip 092c21f0 and stroke bdd24020
    never told the doctor the fact was withheld); every other check of one fact is
    still one row."""
    from app.features.plan_generation.application.candidate_runner import removes_content

    rows = _fact_rows(findings)
    assert {row["gate"] for row in rows} == {"record"}, rows
    checks = [str(row["claim_path"]).split(".")[0] for row in rows if not removes_content(row["code"])]
    assert len(checks) == len(set(checks)), checks


def test_every_fact_finding_names_the_fact_in_the_doctors_own_words(findings):
    for row in _fact_rows(findings):
        assert row.get("subject"), row
        assert row.get("subject_source") == "case", row
    realigned = {
        row["subject"] for row in _fact_rows(findings) if row["code"] == "FACT_SOURCE_QUOTE_ALIGNED"
    }
    # A realigned quotation IS a verbatim span of the case: the sentence the
    # doctor wrote, not the model's near-copy.
    assert realigned == {SENTENCES[1], SENTENCES[2]}, realigned
    refused = [row for row in _fact_rows(findings) if row["code"] != "FACT_SOURCE_QUOTE_ALIGNED"]
    # The quotation check and the removal both name the one invented fact (FIT-4).
    assert {row["subject"] for row in refused} == {INVENTED}, refused


def test_no_two_findings_look_the_same_to_the_doctor(findings):
    """What a card shows: its headline (message_key), the section it is in (the
    path's head: the screen never shows a path) and the item's own words."""
    shown = [
        (row["message_key"], str(row.get("claim_path") or "").split(".")[0].split("[")[0], row.get("subject") or "")
        for row in findings
    ]
    assert len(shown) == len(set(shown)), shown


def test_no_finding_about_items_can_be_raised_without_their_words():
    """THE CLASS, NOT THE INSTANCE. A finding raised anywhere in the pipeline
    that names items (`paths`, `path`, or a spread item carrying one) must carry
    `subjects`, taken there and then. A new check added without them fails
    here, before it can reach a doctor as an anonymous card."""
    import ast

    from tests.pipeline_source import pipeline_files

    missing = []
    for path in pipeline_files():
        text = path.read_text(encoding="utf-8")
        lines = []
        for node in ast.walk(ast.parse(text)):
            if not isinstance(node, ast.Dict):
                continue
            keys = {key.value for key in node.keys if isinstance(key, ast.Constant)}
            if "kind" not in keys and "rule_kind" not in keys:
                continue
            names_items = "paths" in keys or "path" in keys or None in node.keys
            if names_items and "subjects" not in keys:
                lines.append(node.lineno)
        # Availability notices are not findings (no decision is asked of anyone).
        source = text.split("\n")
        missing += [
            f"{path.name}:{n}" for n in lines
            if "availability_notices" not in "\n".join(source[n - 3 : n])
        ]
    assert not missing, f"findings without subjects at {missing}"


def test_a_plan_item_is_named_by_its_own_text():
    from app.features.plan_generation.domain.finding_subjects import subject_at

    plan = {
        "phases": [{"goal": "Мувозанатни яхшилаш", "exercises": [{"name": "Кийиниш машқи", "sets": 1}]}],
        "reassessment": ["Иккинчи ҳафтада юриш тезлигини қайта ўлчанг"],
        "drug_interactions": [],
    }
    assert subject_at("phases.0.exercises.0.sets", plan=plan) == {"text": "Кийиниш машқи", "source": "plan"}
    assert subject_at("phases.0.goal", plan=plan) == {"text": "Мувозанатни яхшилаш", "source": "plan"}
    assert subject_at("reassessment.0", plan=plan)["text"] == "Иккинчи ҳафтада юриш тезлигини қайта ўлчанг"
    # A whole section is named by the screen, not by a subject.
    assert subject_at("drug_interactions", plan=plan) is None
