import asyncio

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _pipeline, CASE


def test_relevant_internal_registry_is_loaded_before_any_external_search(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    pipeline = _pipeline(SchemaDrivenProvider(hooks=candidate_hooks.HOOKS))
    events = []
    lookup, retrieve = pipeline._registry_candidates, pipeline._retrieve

    async def registry(assessment, *args):
        events.append("registry")
        return await lookup(assessment, *args)

    async def evidence(queries, **window):
        events.append("external")
        assert events[0] == "registry", "external searches must follow internal catalogue assessment"
        return await retrieve(queries, **window)

    pipeline._registry_candidates = registry
    pipeline._retrieve = evidence
    result = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1"]))
    assert events[:2] == ["registry", "external"], (events, result.failure)
