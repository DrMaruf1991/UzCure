"""The sign-off packet's hash is the one the production gate verifies.

configured_policy.load_configured_policy compares PLAN_V3_APPROVED_POLICY_HASH
with bundle_from_payload(json).policy_hash(). No script printed that value, so
only tests could compute it (review-backend-pipeline.md §7).
"""

import json
from pathlib import Path

from app.features.plan_generation.policy.bundle import bundle_from_payload
from scripts.policy_bundle_hash import main

DRAFT = Path("policy_bundles/uzcure-rehab-policy-2026-09-05-draft.json")


def test_the_printed_hash_is_the_one_the_approval_gate_verifies(capsys, monkeypatch):
    monkeypatch.delenv("PLAN_V3_POLICY_BUNDLE", raising=False)

    assert main([str(DRAFT)]) == 0

    expected = bundle_from_payload(json.loads(DRAFT.read_text(encoding="utf-8"))).policy_hash()
    assert f"policy_hash={expected}" in capsys.readouterr().out.splitlines()


def test_signing_changes_exactly_the_three_signature_fields(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("PLAN_V3_POLICY_BUNDLE", raising=False)
    signed = json.loads(DRAFT.read_text(encoding="utf-8"))
    signed["policy_version"] = "uzcure-rehab-policy/2026-09-20"
    signed["approved_by"] = "Example physician approval for unit test"
    signed["effective_date"] = "2026-09-20"
    path = tmp_path / "signed.json"
    path.write_text(json.dumps(signed, ensure_ascii=False), encoding="utf-8")

    assert main([str(path), "--against", str(DRAFT)]) == 0

    out = capsys.readouterr().out.splitlines()
    assert "changed_fields=3" in out
    changed = sorted(line.strip().split(":", 1)[0] for line in out if line.startswith("  "))
    assert changed == ["approved_by", "effective_date", "policy_version"]


def test_the_configured_bundle_is_the_default_reference(capsys, monkeypatch):
    monkeypatch.setenv("PLAN_V3_POLICY_BUNDLE", DRAFT.read_text(encoding="utf-8"))

    assert main([str(DRAFT)]) == 0

    assert "changed_fields=0" in capsys.readouterr().out.splitlines()


def test_keys_the_loader_drops_are_named_as_outside_the_hash(capsys, monkeypatch):
    monkeypatch.delenv("PLAN_V3_POLICY_BUNDLE", raising=False)

    main([str(DRAFT)])

    assert "not_covered_by_hash=['_privacy_note']" in capsys.readouterr().out.splitlines()
