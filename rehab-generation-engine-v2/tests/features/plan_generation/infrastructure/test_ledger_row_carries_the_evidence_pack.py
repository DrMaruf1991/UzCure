"""The evidence ledger row names the pack the plan rested on, inside the signed hash.

`write_ledger_entry` hard-coded `guideline_pack_ids=[]` on every row, so the
audit ledger said each plan rested on nothing. The three-layer artifact
records the pack the verifier judged against (`evidence_pack`); those ids now
fill the column and are part of what plan_hash signs, so an edited pack list
no longer verifies against its own plan.
"""

from __future__ import annotations

import hashlib
import json

from app.features.plan_generation.application.plan_signature import signed_object
from app.features.plan_generation.application.ports import GenerationOutcome
from app.features.plan_generation.domain import GeneratePlanCommand
from app.features.plan_generation.infrastructure import ledger_writer
from tests.features.plan_generation.jobs.test_worker import _good_plan


class _DB:
    def __init__(self):
        self.entry = None

    def add(self, obj):
        self.entry = obj

    def commit(self):
        pass


def _cmd() -> GeneratePlanCommand:
    return GeneratePlanCommand.model_validate(
        {"doctor_id": 1, "clinic_id": 1, "patient_id": 7, "case_history_text": "x" * 30,
         "output_language": "uz"}
    )


def _outcome(plan, artifact=None) -> GenerationOutcome:
    return GenerationOutcome(
        plan=plan, llm_input_tokens=1, llm_output_tokens=1, llm_cache_read_tokens=0,
        llm_latency_ms=1, estimated_cost_usd=0.0, ai_suggested_exercise_count=0,
        llm_model="gpt-5.6-sol", artifact=artifact,
    )


def test_the_row_carries_the_artifacts_evidence_pack_ids_and_signs_them():
    artifact = {"evidence_pack": [
        {"evidence_id": "31234567", "pmid": "31234567", "title": "RCT"},
        {"evidence_id": "29876543", "pmid": "29876543", "title": "SR"},
        {"evidence_id": "31234567", "pmid": "31234567", "title": "dup"},
    ]}
    db = _DB()
    ledger_writer.write_ledger_entry(db, cmd=_cmd(), outcome=_outcome(_good_plan(), artifact))
    entry = db.entry
    assert entry.guideline_pack_ids == ["31234567", "29876543"]
    # C7-4: the signed body is the plan projection the delivery sign-off also
    # hashes (plan_signature.signed_object: plan fields, without the name and
    # diagnosis copies the plan row keeps only encrypted).
    canonical = json.dumps(
        signed_object(_good_plan().to_api_dict(), ["31234567", "29876543"]),
        sort_keys=True, separators=(",", ":"), default=str,
    )
    assert entry.plan_hash == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    # A different pack is a different hash, over the same plan body.
    other = _DB()
    ledger_writer.write_ledger_entry(
        other, cmd=_cmd(),
        outcome=_outcome(_good_plan(), {"evidence_pack": [{"evidence_id": "11111111"}]}),
    )
    assert other.entry.plan_hash != entry.plan_hash


def test_a_legacy_outcome_without_an_artifact_falls_back_to_the_exercises_pmids():
    plan = _good_plan()
    plan.phases[0].exercises[0].exercise_id = "NEURO_UL_REACH_001"
    plan.phases[0].exercises[0].evidence_pmids = ["11111111", "22222222"]
    db = _DB()
    ledger_writer.write_ledger_entry(db, cmd=_cmd(), outcome=_outcome(plan))
    assert db.entry.guideline_pack_ids == ["11111111", "22222222"]


def test_a_plan_that_rests_on_nothing_records_an_empty_pack():
    db = _DB()
    ledger_writer.write_ledger_entry(db, cmd=_cmd(), outcome=_outcome(_good_plan()))
    assert db.entry.guideline_pack_ids == []
