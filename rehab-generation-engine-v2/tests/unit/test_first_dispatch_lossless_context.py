"""Normal pipeline requests may remove serialization whitespace, never clinical values."""

import json
from types import SimpleNamespace
import pytest
from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.ports import LLMRequest


@pytest.mark.parametrize(
    "source",
    [
        {
            "shared_context": {
                "case": "A  two-space\nclinical sentence.",
                "late_critical": "Stop if chest pain occurs",
                "dose": "2.5 mg",
                "unicode": "Ўзбекча",
            },
            "claims": [{"path": "last", "text": "Maintain 10 repetitions"}],
        },
        {"source": [None, False, 0, -1, 2.5, {"nested": ["preserve", "order"]}]},
    ],
)
async def test_first_dispatch_is_compact_but_preserves_every_value_and_key_order(source):
    requests = []

    class Provider:
        async def call_with_tool(self, request):
            requests.append(request)
            return SimpleNamespace(tool_input={"ok": True})

    pipeline = CandidatePipeline.__new__(CandidatePipeline)
    pipeline._generation_deadline = None
    pipeline._llm = Provider()
    original = json.dumps(source, ensure_ascii=False, indent=2)
    request = LLMRequest(
        system=[],
        user_message=original,
        tool_schema={},
        tool_name="verify",
        max_output_tokens=100,
        generation_stage="verify_complete_artifact",
    )
    await pipeline._call(request)
    sent = requests[0]
    assert sent.user_message == json.dumps(source, ensure_ascii=False, separators=(",", ":"))
    assert json.loads(sent.user_message) == json.loads(original)
    assert list(json.loads(sent.user_message)) == list(source)
    assert (
        sent.tool_schema == request.tool_schema
        and sent.max_output_tokens == request.max_output_tokens
    )
    assert len(sent.user_message) < len(original)


def test_full_pipeline_compaction_preserves_fixture_plan_and_complete_verdicts(monkeypatch):
    import os
    from pathlib import Path
    from app.features.plan_generation.application import candidate_recovery
    from tests.bench import candidate_hooks
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_candidate_three_stage_pipeline import _run

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 200)
    hooks = {
        "assess_patient_context": candidate_hooks.assess,
        "author_grounded_rehabilitation_plan": candidate_hooks.author,
        "verify_complete_artifact": candidate_hooks.verify,
    }
    real = candidate_recovery.lossless_request
    before = SchemaDrivenProvider(hooks=hooks)
    with monkeypatch.context() as patch:
        patch.setattr(candidate_recovery, "lossless_request", lambda request: request)
        original = _run(before)
    after = SchemaDrivenProvider(hooks=hooks)
    compact = _run(after)
    assert candidate_recovery.lossless_request is real
    assert compact.artifact["plan"] == original.artifact["plan"]
    assert compact.artifact["verdicts"] == original.artifact["verdicts"]
    assert compact.disposition == original.disposition
    assert len(before.calls) == len(after.calls)
    rows = [
        {"stage": a.stage, "before_user_chars": a.user_chars, "after_user_chars": b.user_chars}
        for a, b in zip(before.calls, after.calls)
    ]
    assert all(row["after_user_chars"] <= row["before_user_chars"] for row in rows)
    assert sum(row["after_user_chars"] for row in rows) < sum(
        row["before_user_chars"] for row in rows
    )
    if os.environ.get("CONTEXT_SIZE_REPORT"):
        Path(os.environ["CONTEXT_SIZE_REPORT"]).write_text(
            json.dumps(
                {
                    "fixture_claims": 200,
                    "physical_calls_before": len(before.calls),
                    "physical_calls_after": len(after.calls),
                    "same_plan": True,
                    "same_verdicts": True,
                    "measure": "characters_not_tokens_or_latency",
                    "stages": rows,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
