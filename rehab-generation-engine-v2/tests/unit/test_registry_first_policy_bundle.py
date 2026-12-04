"""The registry-first rule as a policy bundle version (SPEC-ORCHESTRATOR, 2026-10-05).

The signed staging bundle (2026-10-03) is NOT edited: its note still says "a
miss falls through to authored, verified content". A new, unsigned draft
version states the rule the code now enforces. Unsigned and marked draft, it
governs only in development/test (decision CF-1); signing is the owner's step.
No code reads the note: behaviour follows the code whichever bundle governs.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from app.features.plan_generation.policy.bundle import bundle_from_payload

ROOT = Path(__file__).resolve().parents[2]
NEW = ROOT / "policy_bundles" / "uzcure-rehab-policy-2026-10-05.registry-first.draft.json"
STAGING = ROOT / "policy_bundles" / "uzcure-rehab-policy-2026-10-03.staging.json"


def _payload(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_new_version_states_the_registry_first_rule():
    bundle = bundle_from_payload(_payload(NEW))
    note = bundle.exercise_registry_rules["note"]
    assert "falls through to authored" not in note
    assert "searched first, per documented need" in note
    assert "kept only when it cites a retrieved source" in note
    assert "No exercise is written from model memory" in note
    assert bundle.policy_version.endswith("-draft")


def test_the_signed_staging_bundle_is_unchanged():
    assert "a miss falls through to authored, verified content" in _payload(STAGING)["exercise_registry_rules"]["note"]


def test_the_new_version_differs_from_staging_only_in_identity_and_the_registry_rule():
    new, staging = _payload(NEW), _payload(STAGING)
    changed = {key for key in set(new) | set(staging) if new.get(key) != staging.get(key)}
    assert changed == {"policy_version", "effective_date", "approved_by", "exercise_registry_rules"}


def test_an_unsigned_draft_is_refused_outside_development(monkeypatch):
    from app.features.plan_generation.infrastructure import configured_policy
    from app.features.plan_generation.policy.bundle import PolicyBundleError

    payload = _payload(NEW)
    bundle = bundle_from_payload(payload)

    class Settings:
        PLAN_V3_POLICY_BUNDLE = json.dumps(payload)
        PLAN_V3_APPROVED_POLICY_HASH = bundle.policy_hash()

    monkeypatch.setattr("app.features.plan_generation.settings.get_plan_v2_settings", lambda: Settings())
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")  # S1/ENV-1: the class decides
    with pytest.raises(PolicyBundleError, match="unapproved"):
        configured_policy.load_configured_policy()
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "local")
    assert configured_policy.load_configured_policy().policy_version == bundle.policy_version


def test_no_code_reads_the_registry_rule_note():
    """Behaviour follows the code, not the note (the lead's rule for item 7)."""
    readers = []
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"exercise_registry_rules\s*(\[|\.get\()", text):
            readers.append(path.relative_to(ROOT).as_posix())
    assert readers == []
