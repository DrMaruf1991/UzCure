"""Stored-plan reuse must include the executable prompt/schema contract."""
from app.features.plan_generation.engine_identity import CONTRACT_VERSION
from app.features.plan_generation.infrastructure.candidate_checkpoint import candidate_contract_hash
from app.features.plan_generation.infrastructure.request_receipts import _built_by_todays_engine


def artifact(contract_hash):
    value = {'contract_version': CONTRACT_VERSION}
    if contract_hash is not None:
        value['candidate_contract_hash'] = contract_hash
    return {'__meta': {'artifact': value, 'safety': {'media_bindings': []}}}


def test_prompt_schema_change_invalidates_same_version_plan():
    assert not _built_by_todays_engine(None, artifact('superseded-prompt-schema-hash'))


def test_missing_executable_contract_cannot_prove_reuse():
    assert not _built_by_todays_engine(None, artifact(None))


def test_same_executable_contract_remains_reusable():
    assert _built_by_todays_engine(None, artifact(candidate_contract_hash()))

import pytest


# The presentation contract of a three-call run (owner, 2026-10-09): the
# versions, the AUTHOR's four-language instruction and VERIFY's equivalence
# instruction (generation), and the doctor-edit refresh's two prompts. The
# retired TRANSLATION_PROMPT / VERIFICATION_PROMPT have no sender any more.
@pytest.mark.parametrize('module,name', [
    ('plan_presentations', 'MASTER_CONTRACT'),
    ('plan_presentations', 'PRESENTATION_CONTRACT'),
    ('plan_presentations', 'PRESENTATION_SCHEDULING_CONTRACT'),
    ('llm_functions', 'AUTHOR_PRESENTATION_TEXTS_PROMPT'),
    ('llm_functions', 'VERIFY_PRESENTATION_TEXTS_PROMPT'),
    ('presentation_propagation', 'PROPAGATION_PROMPT'),
    ('presentation_propagation', 'PROPAGATION_VERIFY_PROMPT'),
])
def test_presentation_contract_change_invalidates_fingerprint(monkeypatch, module, name):
    import importlib
    owner = importlib.import_module(f'app.features.plan_generation.application.{module}')
    before = candidate_contract_hash()
    monkeypatch.setattr(owner, name, getattr(owner, name) + '-changed')
    assert candidate_contract_hash() != before
