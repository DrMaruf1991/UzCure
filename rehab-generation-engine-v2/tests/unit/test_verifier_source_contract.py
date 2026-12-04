"""Per-request scope, exact captured violations, and real strict adapter parity."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from app.features.plan_generation.application.llm_functions import ARTIFACT_VERIFICATION_SCHEMA
from app.features.plan_generation.application.verifier_source_contract import (
    bind_localization_sources,
    verifier_source_contract,
)
from app.features.plan_generation.infrastructure.openai_provider import (
    _restore_strict_optional_omissions,
    _to_openai_strict_schema,
)


def verdict(path, ids):
    return dict(
        claim_path=path, source_ids=ids, verdict="SUPPORTED", reason_codes=[], repairable=False
    )


def on_wire(row, claims):
    """The row as the strict wire carries it: a localization claim cites nothing.

    Its one source is fully determined by the claim, so the server binds it
    (`bind_localization_sources`) instead of the verifier choosing it.
    """
    localization = {c["claim_path"] for c in claims if c.get("disclosure_source")}
    return {**row, "source_ids": []} if row["claim_path"] in localization else row


def accepts(contract, row):
    schema = _to_openai_strict_schema(contract.schema)["properties"]["verdicts"]["items"]
    wire = {
        **row,
        "repair_instruction": row.get("repair_instruction"),
        "support_in_context": row.get("support_in_context"),
    }
    return Draft202012Validator(schema).is_valid(wire)


def test_typed_contract_cannot_offer_supported_without_sources_or_with_clinical_gap():
    result = verifier_source_contract([{'claim_path': 'uncertainty.3'}], ['case'], coverage_need_ids=[])
    row = dict(verdict('uncertainty.3', []), requirement_state='SUPPORTED', associated_need_ids=[])
    assert not accepts(result, row)
    row['source_ids'] = ['case']
    assert accepts(result, row)
    row['requirement_state'] = 'PATIENT_FACT_MISSING'
    assert not accepts(result, row)
    row.update(verdict='UNSUPPORTED', source_ids=[])
    assert accepts(result, row)


def test_actual_captured_schema_admits_26_invalid_rows_corrected_schema_rejects_all():
    fixture = json.loads(
        (Path(__file__).parents[1] / "fixtures/en_verifier_source_scope.json").read_text(
            encoding="utf-8"
        )
    )
    result = verifier_source_contract(fixture["claims"], fixture["allowed_source_ids"])
    assert result.constrained and result.enum_values < 1000
    old = Draft202012Validator(fixture["captured_schema"]["properties"]["verdicts"]["items"])
    bad = [
        r for r in fixture["response"]["verdicts"] if r["claim_path"] in fixture["rejected_paths"]
    ]
    assert len(bad) == 26 and all(old.is_valid(r) for r in bad)
    assert not any(accepts(result, r) for r in bad)
    good = [
        r
        for r in fixture["response"]["verdicts"]
        if r["claim_path"] not in fixture["rejected_paths"]
    ]
    wire = [on_wire(r, fixture["claims"]) for r in good]
    assert len(good) == 84 and all(accepts(result, r) for r in wire)
    # The ten localization rows cited exactly their own source; the server
    # binds exactly that source back, so every recorded row is reproduced.
    assert sum(r is not w for r, w in zip(good, wire)) == 10
    assert bind_localization_sources(wire, result) == good
    assert accepts(result, verdict("emergency_stop_criteria", []))


def test_claim_source_domains_cannot_leak_in_either_direction():
    claims = [
        {"claim_path": "statements.1"},
        {
            "claim_path": "statements.disclosure_a",
            "disclosure_source": {"disclosure_id": "absence_a"},
        },
        {
            "claim_path": "statements.disclosure_b",
            "disclosure_source": {"disclosure_id": "absence_b"},
        },
    ]
    result = verifier_source_contract(claims, ["fact-06", "patient360:profile", "12345", "EX_1"])
    assert accepts(result, verdict("statements.1", ["fact-06", "12345", "EX_1"]))
    for bad in ("absence_a", "absence_b", "fact-6", "policy_bundle"):
        assert not accepts(result, verdict("statements.1", [bad]))
    # A localization claim chooses no source on the wire; the server binds its own.
    assert accepts(result, verdict("statements.disclosure_a", []))
    for bad in ("absence_a", "absence_b", "fact-06", "12345"):
        assert not accepts(result, verdict("statements.disclosure_a", [bad]))
    bound = bind_localization_sources(
        [verdict("statements.disclosure_a", []), verdict("statements.disclosure_b", []),
         verdict("statements.1", [])], result)
    assert [r["source_ids"] for r in bound] == [["absence_a"], ["absence_b"], []]
    # A citation outside the claim's own source is never rebound: the
    # post-response membership gate judges it as cited.
    stray = verdict("statements.disclosure_a", ["absence_b"])
    assert bind_localization_sources([stray], result) == [stray]
    assert not accepts(result, verdict("statements.unknown", []))


def test_no_source_ids_allows_only_empty_array_and_does_not_require_supported_citations():
    result = verifier_source_contract([{"claim_path": "reassessment"}], [])
    assert result.constrained and accepts(result, verdict("reassessment", []))
    assert not accepts(result, verdict("reassessment", ["invented"]))


def test_strict_optional_null_roundtrip_and_no_cardinality_or_policy_id_changes():
    claims = [
        {"claim_path": "statements.0"},
        {"claim_path": "statements.disclosure_a", "disclosure_source": {"disclosure_id": "a"}},
    ]
    result = verifier_source_contract(claims, ["f"])
    row = {
        **verdict("statements.disclosure_a", []),
        "repair_instruction": None,
        "support_in_context": None,
    }
    envelope = {
        "contract_version": ARTIFACT_VERIFICATION_SCHEMA["properties"]["contract_version"]["enum"][
            0
        ],
        "policy_version": "p",
        "verdicts": [row, deepcopy(row)],
        # Optional server-side (LM-8/PL-7), so the strict wire answers null.
        "possibly_missing_domains": None,
    }
    Draft202012Validator(_to_openai_strict_schema(result.schema)).validate(envelope)
    restored = _restore_strict_optional_omissions(envelope, result.schema)
    assert "possibly_missing_domains" not in restored
    assert all(
        "repair_instruction" not in r and "support_in_context" not in r
        for r in restored["verdicts"]
    )
    Draft202012Validator(result.schema).validate(restored)
    # The wire no longer offers policy_rule_ids (ledger D3-4): nothing read it.
    assert not accepts(result, {**verdict("statements.0", ["f"]), "policy_rule_ids": ["policy_bundle"]})
    assert not accepts(result, {**verdict("statements.0", ["f"]), "source_ids": None})


def test_request_isolation_and_duplicate_submitted_parent_paths():
    baseline = deepcopy(ARTIFACT_VERIFICATION_SCHEMA)
    claims = [{"claim_path": "parent"}, {"claim_path": "parent"}, {"claim_path": "other"}]
    left = verifier_source_contract(claims, ["left"])
    right = verifier_source_contract(claims, ["right"])
    item = left.schema["properties"]["verdicts"]["items"]
    assert item["properties"]["claim_path"]["enum"] == ["parent", "other"]
    item["properties"]["source_ids"]["items"]["enum"].append("mutated")
    assert not accepts(right, verdict("parent", ["left"]))
    assert not accepts(right, verdict("parent", ["mutated"]))
    assert ARTIFACT_VERIFICATION_SCHEMA == baseline


@pytest.mark.parametrize(
    "claims,ids,reason",
    [
        ([], [], "no_submitted_claims"),
        (
            [{"claim_path": "x"}, {"claim_path": "x", "disclosure_source": {"disclosure_id": "a"}}],
            ["f"],
            "ambiguous_claim_source_domain",
        ),
        ([{"claim_path": "x"}], [str(i) for i in range(1000)], "enum_value_limit"),
        ([{"claim_path": "x"}], [str(i) + "z" * 61 for i in range(251)], "enum_string_limit"),
        ([{"claim_path": "x" * 120001}], [], "schema_string_limit"),
    ],
)
def test_unavailable_constraint_reports_reason_and_preserves_original_runtime_contract(
    claims, ids, reason
):
    result = verifier_source_contract(claims, ids)
    assert not result.constrained and result.unavailable_reason == reason
    assert result.schema == ARTIFACT_VERIFICATION_SCHEMA
    assert result.schema is not ARTIFACT_VERIFICATION_SCHEMA


@pytest.mark.asyncio
@pytest.mark.parametrize("bounded_recheck", [False, True])
async def test_actual_pipeline_request_rejects_captured_bad_ids_and_runtime_gate_remains(
    bounded_recheck,
):
    from dataclasses import replace
    from app.features.plan_generation.application.candidate_budget import CaseSignal
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.unit.test_candidate_durable_recovery import response

    fixture = json.loads(
        (Path(__file__).parents[1] / "fixtures/en_verifier_source_scope.json").read_text(
            encoding="utf-8"
        )
    )
    requests = []

    # REWRITTEN (S8 (staging 2026-10-10, staging-probes/S8): the strict schema heads the provider's cached prefix; per-request enums made every verify request unique (first difference ~200 tokens in) and verify never hit the cache (0 cached tokens, 4/4).) This test also asserted that the WIRE schema rejected the
    # captured bad rows (per-request source enums). The wire is now one schema for every
    # job; the independent runtime gate below is what rejects them, and still does.
    class Provider:
        async def call_with_tool(self, request):
            requests.append(request)
            # Deliberately bypass provider schema validation to challenge the
            # independent runtime gate with the actual captured invalid rows.
            answer = deepcopy(fixture["response"])
            # Replay the captured invalid source rows under the current envelope.
            answer["contract_version"] = request.tool_schema["properties"]["contract_version"]["enum"][0]
            return replace(response(), tool_input=answer)

    pipe = CandidatePipeline(
        llm=Provider(),
        evidence_retriever=None,
        exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
    )
    claims = [{**c, "text": f"Synthetic text for {c['claim_path']}"} for c in fixture["claims"]]
    rows, calls = await pipe._verify(
        statements=claims,
        assessment={"facts": [{"fact_id": i} for i in fixture["allowed_source_ids"]]},
        pack=[],
        target_language="en",
        signal=CaseSignal(claim_count=len(claims)),
        bounded_recheck=bounded_recheck,
    )
    assert len(requests) == len(calls) == 1
    assert "emergency_stop_criteria" in {
        c["claim_path"] for c in json.loads(requests[0].user_message)["claims"]
    }
    rejected = [r for r in rows if r["claim_path"] in fixture["rejected_paths"]]
    assert len(rejected) == 26
    assert all(
        r["verdict"] == "UNSUPPORTED" and "SOURCE_ID_NOT_RETRIEVED" in r["reason_codes"]
        for r in rejected
    )


@pytest.mark.asyncio
async def test_the_one_verification_request_asks_exactly_its_submitted_paths():
    """VERIFY is one request (owner, 2026-10-09: three paid calls), 170 claims
    included: its input submits exactly those claims, every claim is answered, and
    nothing runs beside it. REWRITTEN: it also pinned a claim_path enum of exactly the
    submitted claims on the wire; S8 (staging 2026-10-10, staging-probes/S8): the strict schema heads the provider's cached prefix; per-request enums made every verify request unique (first difference ~200 tokens in) and verify never hit the cache (0 cached tokens, 4/4). The wire schema now names no claim path."""
    import asyncio
    from dataclasses import replace
    from app.features.plan_generation.application.candidate_budget import CaseSignal
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.llm_functions import CONTRACT_VERSION
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.unit.test_candidate_durable_recovery import response

    requests = []
    active = peak = 0

    class Provider:
        async def call_with_tool(self, request):
            nonlocal active, peak
            requests.append(request)
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            claims = json.loads(request.user_message)["claims"]
            assert [c["claim_path"] for c in claims] == [f"reassessment.{i}" for i in range(170)]
            assert "claim_path\": {\"enum" not in json.dumps(request.tool_schema)
            assert "enum" not in request.tool_schema["properties"]["verdicts"]["items"]["properties"]["claim_path"]
            return replace(
                response(),
                tool_input={
                    "contract_version": CONTRACT_VERSION,
                    "policy_version": "test",
                    "verdicts": [verdict(c["claim_path"], []) for c in claims],
                },
            )

    pipe = CandidatePipeline(
        llm=Provider(),
        evidence_retriever=None,
        exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
    )
    claims = [{"claim_path": f"reassessment.{i}", "text": str(i)} for i in range(170)]
    rows, calls = await pipe._verify(
        statements=claims,
        assessment={},
        pack=[],
        target_language="en",
        signal=CaseSignal(claim_count=170),
    )
    assert len(requests) == len(calls) == peak == 1
    assert len(rows) == 170
    assert len(json.loads(requests[0].user_message)["claims"]) == 170


@pytest.mark.asyncio
async def test_pipeline_oversize_fallback_is_operator_only_and_does_not_buy_another_call(caplog):
    """REWRITTEN (S8). It pinned the oversize FALLBACK: a contract too large to enumerate
    sent the unbound schema and logged verifier_source_constraint_unavailable, while every
    other request sent per-request enums. The wire is now that one unbound schema for every
    request, whatever the source count, so there is no fallback to log; still one call,
    one row, and no private source id in the operator log."""
    from app.features.plan_generation.application.candidate_budget import CaseSignal
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.unit.test_candidate_verification_capacity import CapacityProvider

    provider = CapacityProvider()
    pipe = CandidatePipeline(
        llm=provider,
        evidence_retriever=None,
        exercise_repo=None,
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
    )
    rows, calls = await pipe._verify(
        statements=[{"claim_path": "reassessment.0", "text": "Synthetic statement"}],
        assessment={"facts": [{"fact_id": f"private-source-{i}"} for i in range(1000)]},
        pack=[],
        target_language="en",
        signal=CaseSignal(claim_count=1),
    )
    assert len(provider.requests) == len(calls) == len(rows) == 1
    assert provider.requests[0].tool_schema == ARTIFACT_VERIFICATION_SCHEMA
    assert "private-source" not in caplog.text
    assert "private-source" not in json.dumps(provider.requests[0].tool_schema)
    assert "verifier_source_constraint_unavailable" not in json.dumps(rows)


def test_typed_localization_can_be_faithful_while_the_fact_is_still_missing():
    path = "statements.disclosure_absence_a"
    result = verifier_source_contract([{"claim_path": path, "disclosure_source": {"disclosure_id": "absence_a"}}],
                                     ["case"], coverage_need_ids=[])
    row = dict(verdict(path, []), requirement_state="PATIENT_FACT_MISSING", associated_need_ids=[])
    assert result.constrained and accepts(result, row)
    assert not accepts(result, dict(row, source_ids=["absence_a"]))
    assert not accepts(result, dict(row, source_ids=["case"]))
    # Bound to its one source, the faithful translation passes the server's
    # independent coverage check while the fact stays missing.
    from app.features.plan_generation.application.recommendation_coverage import validate_states

    (bound,) = bind_localization_sources([row], result)
    assert bound["source_ids"] == ["absence_a"]
    claim = {"claim_path": path, "disclosure_source": {"disclosure_id": "absence_a"},
             "provenance": {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "source_localization"}}
    assert validate_states([bound], claims=[claim]) is None
    assert validate_states([row], claims=[claim]) is not None
