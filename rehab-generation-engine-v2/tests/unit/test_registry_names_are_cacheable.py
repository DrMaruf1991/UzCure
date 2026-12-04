"""Call 1 carries no registry name list, and its static prefix never holds patient text (RG-4).

The previous contract put every maintained registry name (2,424 names, 85,559 bytes, 20,327 tokens) into
Call 1's cached prefix so the assessor could copy exact names. RG-4 removed it: Call 1 writes short task
phrases and the registry resolves them. What remains of this test's original purpose is kept: the case
never enters the cached system prefix, and the prefix is identical across cases and languages.
"""
import asyncio
import json

from app.features.plan_generation.application.ports import RegistryVocabulary
from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _pipeline, CASE


def test_call_one_sends_no_registry_names_and_keeps_patient_text_out_of_its_static_prefix(monkeypatch):
    seen = []
    def assess(request, value):
        seen.append(request)
        return candidate_hooks.assess(request, value)
    monkeypatch.setattr(candidate_hooks, 'AUTHORED_STATEMENT_COUNT', 12)
    pipeline = _pipeline(SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, 'assess_patient_context': assess}))
    names = ('Maintained functional task one', 'Maintained functional task two')
    async def vocabulary():
        return RegistryVocabulary(('generic',), (), (), (), names)
    pipeline._exercises.vocabulary = vocabulary
    asyncio.run(pipeline.run(case_text=CASE, target_language='en', source_ids=['case_history']))
    request = seen[0]
    system = '\n'.join(block['text'] for block in request.system)
    for name in names:
        assert name not in system
        assert name not in request.user_message
    assert CASE not in system
    payload = json.loads(request.user_message)
    assert payload['case'] == CASE
    asyncio.run(pipeline.run(case_text=CASE + ' A second source observation.', target_language='ru', source_ids=['case_history']))
    second = seen[1]
    assert request.system == second.system
    assert request.user_message != second.user_message
