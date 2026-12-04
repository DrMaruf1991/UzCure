"""Actual pipeline transport/admission; scripted judgments are not language-quality proof."""
import json
from copy import deepcopy
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application import plan_presentations as p
from app.features.plan_generation.infrastructure.openai_provider import _restore_strict_optional_omissions
from tests.contract_conformance import harness
from tests.unit import test_the_author_writes_every_presented_text_in_four_languages as transport
from tests.unit.test_numeric_equivalence_evidence import EN, TEXTS, alignments


def test_ordinary_presentations_send_no_unused_numeric_contract(monkeypatch):
    class OrdinaryCapture(transport.Capture):
        async def call_with_tool(self, req):
            if req.generation_stage == "verify_complete_artifact":
                self.verification = req
            return await super().call_with_tool(req)

    monkeypatch.setattr(transport, "Capture", OrdinaryCapture)
    outcome, provider = transport._run()
    assert outcome.artifact is not None
    assert len(provider.calls) == 3
    shared = json.loads(provider.verification.user_message)["shared_context"]
    assert shared["presentation_texts"]
    assert "numeric_equivalence_required" not in shared
    assert "numeric_equivalence" not in provider.verification.tool_schema["properties"]


@pytest.mark.parametrize("vendor", harness.VENDORS)
@pytest.mark.parametrize("mode", ["complete", "missing", "omitted", "empty_alignment", "unknown_id", "duplicate", "false", "changed"])
def test_the_same_third_call_supplies_pair_bound_evidence_without_extra_requests(monkeypatch, mode, vendor):
    class NumericCapture(transport.Capture):
        def __init__(self, transform=None):
            super().__init__(transform)
            self.verification = None

        async def call_with_tool(self, req):
            response = await super().call_with_tool(req)
            if req.generation_stage == transport.AUTHOR:
                answer = deepcopy(response.tool_input)
                texts = {"en": EN, "ru": TEXTS["ru"], "uz": "2-hujjatni ko'ring; 4-kuni.",
                         "uz_cyrl": TEXTS["uz-cyrl"]}
                if mode == "changed":
                    texts["ru"] = texts["ru"].replace("2-", "3-")
                answer["plan"]["phases"][0]["goal"] = texts
                self.answer = deepcopy(answer)
                return replace(response, tool_input=answer)
            if req.generation_stage == "verify_complete_artifact":
                self.verification = req
                shared = json.loads(req.user_message)["shared_context"]
                row = next(row for row in shared["presentation_texts"] if row["en"] == EN)
                answer = deepcopy(response.tool_input)
                for judged in answer["presentation_fidelity"]:
                    if judged["id"] == row["id"]:
                        judged.update(ru=mode != "false", uz=True, uz_cyrl=True)
                answer["presentation_issues"] = [issue for issue in answer["presentation_issues"] if issue["id"] != row["id"]]
                answer["numeric_equivalence"] = ([] if mode == "missing" else [
                    {"id": row["id"], "language": key, "alignments": alignments()}
                    for key in ("ru", "uz", "uz_cyrl")])
                if mode == "duplicate":
                    answer["numeric_equivalence"].append(deepcopy(answer["numeric_equivalence"][0]))
                elif mode == "omitted":
                    answer.pop("numeric_equivalence")
                elif mode == "empty_alignment":
                    for proof in answer["numeric_equivalence"]:
                        proof["alignments"] = []
                elif mode == "unknown_id":
                    for proof in answer["numeric_equivalence"]:
                        proof["id"] = "not_requested"
                strict = harness.compiled_wire(req.tool_schema, vendor)
                wire = harness.to_strict_instance(answer, strict)
                assert Draft202012Validator(strict).is_valid(wire), (mode, vendor)
                restored = _restore_strict_optional_omissions(wire, req.tool_schema)
                return replace(response, tool_input=restored)
            return response

    monkeypatch.setattr(transport, "Capture", NumericCapture)
    outcome, provider = transport._run()
    assert len(provider.calls) == 3
    assert outcome.artifact is not None, (outcome.disposition, outcome.failure, outcome.findings[-2:])
    shared = json.loads(provider.verification.user_message)["shared_context"]
    row = next(row for row in shared["presentation_texts"] if row["en"] == EN)
    assert {(item["id"], item["language"]) for item in shared["numeric_equivalence_required"]} >= {
        (row["id"], key) for key in ("ru", "uz", "uz_cyrl")}
    # A PROOF TASK CARRIES THE EXACT PAIR IT PROVES (staging 4df1: an ID-only task
    # drew spans from other rows). Every item names its own en and target bytes.
    rows = {r["id"]: r for r in shared["presentation_texts"]}
    for item in shared["numeric_equivalence_required"]:
        assert (item["en"], item["target"]) == (rows[item["id"]]["en"], rows[item["id"]][item["language"]]), item
    assert row["uz"] == p.presented_text("2-hujjatni ko'ring; 4-kuni.", "uz")
    views = outcome.artifact["plan_presentations"]
    master = outcome.artifact["clinical_master"]
    for lang in TEXTS:
        ready = mode == "complete" or (lang != "ru" and mode in {"false", "changed", "duplicate"})
        assert views["presentations"][lang]["state"] == ("READY" if ready else "UNVERIFIED")
        if ready:
            body = p.materialize_presentation(master, views["presentations"][lang], expected_language=lang)
            assert body["phases"][0]["goal"] == row[p.PlanLanguage(lang).wire_key]
