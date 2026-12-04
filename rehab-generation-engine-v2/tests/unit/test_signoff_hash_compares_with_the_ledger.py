"""C7-4: the delivery sign-off's plan hash is comparable with the ledger's.

`evidence_ledger.plan_hash` hashed `GeneratedPlan.to_api_dict()` plus the pack ids
(ledger_writer.write_ledger_entry); `doctor_signoffs.plan_hash_at_signoff` hashed the
plan row's whole `ai_raw_response` (doctor_signoff_service.create_signoff via
plan_writer._write_signoff_best_effort): the job result with `__meta`, verdict and
escalation, the name and diagnosis blanked, and for Uzbek Latin every apostrophe
rewritten. Different objects, so the two could never be equal, and an approval of
the plan as generated could not be told from one after edits.

Driven through the real worker result builder, ledger writer, plan-row projection
and sign-off writer; the ledger row is real SQL on SQLite.
"""
from __future__ import annotations

import copy
import json
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.features.plan_generation.application.ports import GenerationOutcome
from app.features.plan_generation.domain import GeneratePlanCommand
from app.features.plan_generation.infrastructure import ledger_writer
from app.features.plan_generation.infrastructure import plan_writer as plan_writer_module
from app.features.plan_generation.infrastructure.plan_writer import SqlPlanWriter
from app.features.plan_generation.jobs import worker
from app.services.rehab import doctor_signoff_service
from tests.features.plan_generation.jobs.test_worker import _good_plan

PACK = [{"evidence_id": "31234567", "pmid": "31234567"}]


def _cmd(language: str) -> GeneratePlanCommand:
    return GeneratePlanCommand.model_validate(
        {"doctor_id": 1, "clinic_id": 1, "patient_id": 7, "case_history_text": "x" * 30,
         "output_language": language}
    )


def _outcome(language: str) -> GenerationOutcome:
    plan = _good_plan()
    plan.output_language = language
    # An apostrophe the Uzbek-Latin walk rewrites in the delivered result.
    plan.phases[0].goal = "Yo'l bo'ylab yurish"
    return GenerationOutcome(
        plan=plan, llm_input_tokens=1, llm_output_tokens=1, llm_cache_read_tokens=0,
        llm_latency_ms=1, estimated_cost_usd=0.0, ai_suggested_exercise_count=0,
        llm_model="gpt-5.6-sol", artifact={"evidence_pack": PACK},
    )


def _generate(language: str):
    """The worker's order: result, then the ledger row over it, then the result names the row."""
    cmd, outcome = _cmd(language), _outcome(language)
    review = worker._outcome_to_result(outcome, cmd=cmd)
    entry = worker.build_ledger_entry(cmd=cmd, outcome=outcome, review=review)
    review["__meta"]["evidence_ledger_id"] = str(entry.plan_id)
    return entry, review


@pytest.fixture
def signoffs(monkeypatch):
    seen: list[dict] = []

    def capture(*, db, plan_id, doctor_user_id, action, plan_json):
        plan_hash, _, _ = doctor_signoff_service.sign_plan(plan_json)
        seen.append({"plan_id": plan_id, "hash": plan_hash})

    monkeypatch.setattr(doctor_signoff_service, "create_signoff", capture)
    return seen


def _writer(entry) -> SqlPlanWriter:
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE evidence_ledger (plan_id TEXT PRIMARY KEY, patient_id INTEGER, "
            "guideline_pack_ids TEXT)"
        ))
        conn.execute(
            text("INSERT INTO evidence_ledger VALUES (:p, 7, :g)"),
            {"p": str(entry.plan_id), "g": json.dumps(entry.guideline_pack_ids)},
        )
    w = SqlPlanWriter.__new__(SqlPlanWriter)
    w._db = sessionmaker(bind=engine)()
    return w


def _sign_off(entry, ai_raw, signoffs) -> str:
    _writer(entry)._write_signoff_best_effort(plan_id=1, patient_id=7, doctor_id=3, ai_raw=ai_raw)
    [signed] = signoffs
    assert str(signed["plan_id"]) == str(entry.plan_id)
    return signed["hash"]


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz-cyrl"])
def test_an_unedited_approval_reproduces_the_ledger_hash(language, signoffs):
    entry, result = _generate(language)
    ai_raw = plan_writer_module._without_artifact(result)

    assert _sign_off(entry, ai_raw, signoffs) == entry.plan_hash


def test_an_edited_approval_differs_from_the_ledger_hash(signoffs):
    entry, result = _generate("en")
    edited = copy.deepcopy(plan_writer_module._without_artifact(result))
    edited["phases"][0]["goal"] = "A goal the doctor wrote"

    assert _sign_off(entry, edited, signoffs) != entry.plan_hash


def test_the_envelope_is_not_the_plan(signoffs):
    """A server envelope field (escalation, __meta) never reads as a plan edit."""
    entry, result = _generate("en")
    ai_raw = copy.deepcopy(plan_writer_module._without_artifact(result))
    ai_raw["escalation_level"] = "escalated"
    ai_raw["__meta"]["self_check"] = {"ok": False}

    assert _sign_off(entry, ai_raw, signoffs) == entry.plan_hash
