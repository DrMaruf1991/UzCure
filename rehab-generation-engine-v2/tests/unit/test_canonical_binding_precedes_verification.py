import asyncio
import json
from dataclasses import replace

from tests.bench import candidate_hooks
from tests.bench.schema_double import SchemaDrivenProvider
from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _pipeline, CASE


def test_verifier_reads_the_canonical_name_that_will_be_delivered(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    observed = []

    def author(req, value):
        value = candidate_hooks.author(req, value)
        value["plan"]["phases"][0]["exercises"][0]["name"] = "Authored synonym"
        return value

    def verify(req, value):
        observed.append(json.loads(req.user_message)["shared_context"]["plan"])
        return candidate_hooks.verify(req, value)

    pipeline = _pipeline(SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS,
        "author_grounded_rehabilitation_plan": author, "verify_complete_artifact": verify}))
    result = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1"]))
    assert result.artifact is not None, result.findings
    assert observed[0]["phases"][0]["exercises"][0]["name"] == result.artifact["plan"]["phases"][0]["exercises"][0]["name"]
    assert observed[0]["phases"][0]["exercises"][0]["name"] != "Authored synonym"


def test_invalid_stored_translation_is_never_offered_or_bound(monkeypatch):
    # HX F§4.1: a row without a valid stored name in the plan language used to be
    # offered, selected and then stop the job at binding. It is now never offered
    # (REGISTRY_ROWS_UNTRANSLATED): no invalid name reaches the plan and the job
    # is not stopped over it.
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    provider = SchemaDrivenProvider(hooks=candidate_hooks.HOOKS)
    pipeline = _pipeline(provider)
    pipeline._exercises.pool = [replace(r, display_name_en="\ufffd", canonical_name="\ufffd") for r in pipeline._exercises.pool]
    result = asyncio.run(pipeline.run(case_text=CASE, target_language="en", source_ids=["src-1"]))
    assert "�" not in str(result.artifact or {})
    assert any(f.get("kind") == "registry_rows_untranslated" for f in result.findings)
