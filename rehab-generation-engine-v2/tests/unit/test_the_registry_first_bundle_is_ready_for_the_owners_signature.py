"""SPEC-POLICY-NOTE: the registry-first bundle is complete but for the owner's signature.

The governing staging bundle (2026-10-03) states the superseded rule in its
`exercise_registry_rules.note`: "a miss falls through to authored, verified
content". The owner's spec (SPEC-ORCHESTRATOR, 2026-10-05) replaced it, and the
unsigned draft `uzcure-rehab-policy-2026-10-05.registry-first.draft.json` states
the new rule. Signing is the owner's act (decision CF-1: an unsigned or draft
bundle governs only in development/test); it is NOT done here, and no file in
the repository is signed by this test.

What this file proves, so that the signature is the ONLY remaining step:

1. Every sentence of the draft's rule is enforced by code, each by a named test
   that exists (a sentence without one is a promise the bundle cannot keep).
2. The draft's own text - the second system block every call sends - carries
   no clinical vocabulary and no clinical example shape (the model-facing
   guards scan only the staging bundle).
3. The signing mechanics work on this exact content: once `approved_by` names
   the signer, the draft suffix is removed and the effective date is set, the
   CF-1 boundary admits it outside development under the hash
   `scripts/policy_bundle_hash.py` prints, and the bundle permits dispatching
   the case to the configured provider. Done on an in-memory copy only.
"""

from __future__ import annotations

import importlib
import io
import json
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from app.features.plan_generation.policy.bundle import bundle_from_payload

ROOT = Path(__file__).resolve().parents[2]
DRAFT = ROOT / "policy_bundles" / "uzcure-rehab-policy-2026-10-05.registry-first.draft.json"

# Each statement of the draft's rule -> the tests that enforce it in code.
ENFORCED_BY = {
    "searched first, per documented need, over all of its exercises": [
        # S8: the per-need binding moved from the wire to the server (one schema for every job).
        "tests/unit/test_registry_first_orchestration_rules.py::test_the_wire_is_one_schema_for_every_job_and_the_server_binds_each_need",
        "tests/unit/test_registry_first_orchestration_rules.py::test_decisions_are_checked_against_the_needs_own_candidates",
        "tests/unit/test_orchestrator_registry_first_end_to_end.py::test_without_a_gap_three_physical_calls_and_no_external_exercise_search",
    ],
    "the model decides what to search and which offered candidate serves each need": [
        "tests/unit/test_registry_first_orchestration_rules.py::test_decisions_are_checked_against_the_needs_own_candidates",
    ],
    "A registry exercise needs no literature retrieval and names the need it serves": [
        "tests/unit/test_registry_first_orchestration_rules.py::test_a_registry_exercise_must_name_a_need_that_offered_it",
    ],
    "an id not offered for that need is withheld": [
        "tests/unit/test_orchestrator_registry_first_end_to_end.py::test_unoffered_ids_and_an_exercise_from_memory_are_withheld_and_the_plan_is_delivered",
    ],
    "Only when no offered candidate fits a need is the literature searched for it": [
        "tests/unit/test_orchestrator_registry_first_end_to_end.py::test_with_a_gap_three_physical_calls_and_three_logical_calls",
        "tests/unit/test_registry_first_orchestration_rules.py::test_no_internal_fit_without_a_searchable_query_is_named_not_searched",
    ],
    "an exercise outside the registry is kept only when it cites a retrieved source": [
        "tests/unit/test_registry_first_orchestration_rules.py::test_an_exercise_outside_the_registry_needs_a_retrieved_citation",
    ],
    "otherwise it is withheld and named to the doctor": [
        "tests/unit/test_verified_external_exercise_fallback.py::test_an_external_exercise_without_a_retrieved_citation_is_withheld",
        "tests/unit/test_orchestrator_registry_first_end_to_end.py::test_an_uncited_gap_exercise_is_withheld_by_the_server",
    ],
    "No exercise is written from model memory": [
        "tests/unit/test_registry_first_orchestration_rules.py::test_the_author_prompt_removes_the_memory_permission",
    ],
    "Registry ids must exist": [
        "tests/unit/test_registry_first_orchestration_rules.py::test_an_invented_origin_id_in_a_need_is_an_invented_id",
        "tests/unit/test_verified_external_exercise_fallback.py::test_forged_canonical_id_is_not_downgraded_to_external_fallback",
    ],
    "media binds only to exact canonical media": [
        "tests/unit/test_registry_media_content_authority.py::test_real_registry_conversion_and_binder_keep_unreviewed_candidate_unbound",
        "tests/unit/test_registry_media_content_authority.py::test_writer_cannot_restore_unreviewed_catalog_or_classify_bare_url_as_doctor_added",
    ],
    "video never drives selection": [
        "tests/unit/test_registry_media_content_authority.py::test_author_candidate_payload_excludes_media_authority_and_preview_urls",
        "tests/unit/test_registry_media_content_authority.py::test_executed_three_call_pipeline_does_not_send_media_review_to_provider",
    ],
}
STRUCTURED = {
    "selection_order": ("internal_registry_first_per_need", ENFORCED_BY["searched first, per documented need, over all of its exercises"]),
    "registry_miss": (
        "external_retrieval_then_cited_authoring_or_withhold",
        ENFORCED_BY["an exercise outside the registry is kept only when it cites a retrieved source"],
    ),
}


def _draft() -> dict:
    return json.loads(DRAFT.read_text(encoding="utf-8"))


def _node_exists(node: str) -> bool:
    path, _, name = node.partition("::")
    module = importlib.import_module(path[: -len(".py")].replace("/", "."))
    return callable(getattr(module, name, None))


def test_every_statement_of_the_rule_is_in_the_draft_and_enforced_by_a_test():
    rules = _draft()["exercise_registry_rules"]
    note = rules["note"]
    for statement, nodes in ENFORCED_BY.items():
        assert statement in note, f"the draft no longer states: {statement!r}"
        missing = [node for node in nodes if not _node_exists(node)]
        assert not missing, f"{statement!r} names no existing enforcing test: {missing}"
    for key, (value, nodes) in STRUCTURED.items():
        assert rules.get(key) == value, (key, rules.get(key))
        assert all(_node_exists(node) for node in nodes)
    # Every sentence of the note is covered by a mapped statement.
    sentences = [s.strip() for s in note.replace(";", ".").split(".") if s.strip()]
    uncovered = [s for s in sentences if not any(statement in s for statement in ENFORCED_BY)]
    assert uncovered == [], f"sentences no test enforces: {uncovered}"


def test_the_drafts_model_facing_text_carries_no_clinical_vocabulary_or_example():
    from tests.independence.test_no_hardcoded_clinical_data import DISEASES, DRUGS, EMERGENCY, _hits
    from tests.independence.test_no_language_lexicons_or_clinical_examples import (
        _schema_text,
        clinical_example_findings,
    )

    payload = bundle_from_payload(_draft()).canonical_payload()
    text = "\n".join(_schema_text(payload))
    assert _hits(text, DISEASES | DRUGS | EMERGENCY) == set()
    assert clinical_example_findings({"policy.block": text}) == []


def _signed_copy() -> dict:
    """What the owner's signature changes, applied to an in-memory copy (never written)."""
    payload = _draft()
    payload["approved_by"] = "Signer named by the owner at signing (test copy, not a signature)"
    payload["policy_version"] = payload["policy_version"].removesuffix("-draft")
    payload["effective_date"] = datetime.now(timezone.utc).date().isoformat()  # the loader compares UTC dates
    return payload


def _settings(monkeypatch, payload: dict, approved_hash: str) -> None:
    class Settings:
        PLAN_V3_POLICY_BUNDLE = json.dumps(payload)
        PLAN_V3_APPROVED_POLICY_HASH = approved_hash

    monkeypatch.setattr("app.features.plan_generation.settings.get_plan_v2_settings", lambda: Settings())


def _printed_hash(path_or_payload, tmp_path: Path) -> str:
    import scripts.policy_bundle_hash as hash_script

    target = tmp_path / "bundle.json"
    target.write_text(json.dumps(path_or_payload), encoding="utf-8")
    out = io.StringIO()
    with redirect_stdout(out):
        hash_script.main([str(target), "--against", str(target)])
    return next(line for line in out.getvalue().splitlines() if line.startswith("policy_hash=")).split("=", 1)[1]


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_once_signed_the_exact_content_is_admitted_outside_development(monkeypatch, tmp_path, environment):
    from app.features.plan_generation.infrastructure import configured_policy
    from app.features.plan_generation.policy.bundle import PolicyBundleError

    signed = _signed_copy()
    printed = _printed_hash(signed, tmp_path)
    assert printed == bundle_from_payload(signed).policy_hash()
    monkeypatch.setenv("ENVIRONMENT", environment)
    monkeypatch.setenv("DEPLOYMENT_CLASS", environment)  # S1/ENV-1: the class decides

    _settings(monkeypatch, signed, printed)
    governing = configured_policy.load_configured_policy()
    assert governing.exercise_registry_rules == _draft()["exercise_registry_rules"]
    monkeypatch.setattr(configured_policy, "_ALERTED", set())
    configured_policy.require_generation_policy()  # the case may go to the configured provider

    # The draft itself, as committed, stays refused there (CF-1)...
    draft = _draft()
    _settings(monkeypatch, draft, bundle_from_payload(draft).policy_hash())
    with pytest.raises(PolicyBundleError, match="unapproved"):
        configured_policy.load_configured_policy()
    # ...and a signature over different content does not admit it.
    _settings(monkeypatch, signed, bundle_from_payload(draft).policy_hash())
    with pytest.raises(PolicyBundleError):
        configured_policy.load_configured_policy()
