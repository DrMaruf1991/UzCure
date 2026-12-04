"""C1-10: the generation's safety meta is not PHI-free, so its case-text keys never reach the plain plan row.

`candidate_safety_meta` documented "Everything here is PHI-free", yet it carries case-derived text:
`disclosure_provenance` rows quote assessment conflicts and missing facts, `disclosed_absences` repeats
them, `evidence_query_audit` / `evidence_need_routing` hold the search requests built from the case, and
`registry_names_rebound[].was` is author text. The job stores it encrypted, but approval copies the job
result's `__meta` into `rehab_plans.ai_raw_response`, a plain JSON column, through
`plan_writer._without_artifact`. The projection now removes those keys; nothing reads them from a plan
row (the review screen reads `disclosure_provenance` from the job's encrypted artifact).
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.features.plan_generation.application.candidate_runner import candidate_safety_meta
from app.features.plan_generation.infrastructure.plan_writer import _without_artifact
from app.features.plan_generation.jobs.recovery import _canonical

CASE = "ZZCASE77 pain after fall from horse, takes warfarin"


def _outcome():
    return SimpleNamespace(
        evidence_query_audit=[{"kind": "pubmed_dispatch", "query": CASE, "http_requests": []}],
        logical_stages=["assess", "author", "verify"],
        physical_calls=3,
        calls=[SimpleNamespace(replayed=False)],
        physical_call_accounting={"logical": 3},
        aborted_attempts=[],
        complexity_class="standard",
        budget_drivers=[],
        evidence_pack_size=2,
        evidence_retrievals=1,
        evidence_need_routing=[{"need": CASE, "route": "search"}],
        registry_offered=40,
        registry_targeting={"requested": ["balance"]},
        registry_pool_ids=["ex-1"],
        privacy_quarantined=[],
        withheld_reasons={"phases.0.exercises.1": "verdict:UNSUPPORTED"},
        model_authored_exercises=[],
        withheld_paths=["phases.0.exercises.1"],
        repaired_paths=[],
        repair_used=False,
        gates=[{"gate": "repair", "decision": "skipped", "reason": "nothing repairable"}],
        findings=[],
        segment_seconds={"provider": 40.0},
        wall_seconds=60.0,
        context_trim={},
        routing_meta={},
        registry_names_rebound=[{"path": "phases.0.exercises.0", "was": CASE, "now": "Registry name"}],
        disclosed_absences=[CASE],
        disclosure_provenance=[{"text": CASE, "source_kind": "assessment_conflict"}],
        availability_notices=[],
        source_preparation_redactions=[],
        attested_label_lines=0,
        media_bindings=[{"claim_path": "phases.0.exercises.0", "media_state": "BOUND"}],
        artifact=None,
        policy_version="v",
        policy_hash="h",
    )


def _result():
    return {
        "plan_metadata": {"patient_id": "7"},
        "phases": [{"phase_number": 1}],
        "__meta": {"safety": candidate_safety_meta(_outcome()), "model": "m", "artifact": {"signed": True}},
    }


def test_the_plan_row_keeps_no_case_text_from_the_safety_meta():
    assert CASE in json.dumps(_result(), ensure_ascii=False)  # the job's encrypted copy keeps it
    row = _without_artifact(_result())
    assert "ZZCASE77" not in json.dumps(row, ensure_ascii=False)


def test_what_plan_row_readers_use_stays():
    safety = _without_artifact(_result())["__meta"]["safety"]
    assert safety["pipeline"] == "three-layer"  # candidate_safety_block / is_candidate_result
    assert safety["media_bindings"] and safety["withheld_paths"] and safety["gates"]
    assert safety["policy_hash"] == "h"


def test_recovery_still_matches_a_row_written_before_the_change():
    stored = {k: v for k, v in _result().items()}
    stored["__meta"] = {k: v for k, v in stored["__meta"].items() if k != "artifact"}
    assert _canonical(stored) == _canonical(_result())


def test_the_safety_meta_no_longer_claims_to_be_phi_free():
    assert "Everything here is PHI-free" not in (candidate_safety_meta.__doc__ or "")
