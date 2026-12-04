"""A checkpoint binds the actual policy-dependent provider contract."""
from copy import deepcopy

from app.features.plan_generation.application import candidate_pipeline as cp
from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash


def test_minimum_evidence_prompt_change_invalidates_checkpoint(monkeypatch):
    before = candidate_contract_hash()
    original = cp.CandidatePipeline._assessment_prompt

    def changed(self):
        prompt = original(self)
        return prompt + "\nChanged minimum-evidence contract." if self._execution.minimum_evidence else prompt

    monkeypatch.setattr(cp.CandidatePipeline, "_assessment_prompt", changed)
    assert candidate_contract_hash() != before


def test_source_bound_schema_change_invalidates_checkpoint(monkeypatch):
    before = candidate_contract_hash()
    original = cp.assessment_schema

    def changed(*args, **kwargs):
        schema = deepcopy(original(*args, **kwargs))
        schema["properties"]["current_acute_status"]["description"] += " Changed assessment contract."
        return schema

    monkeypatch.setattr(cp, "assessment_schema", changed)
    assert candidate_contract_hash() != before
