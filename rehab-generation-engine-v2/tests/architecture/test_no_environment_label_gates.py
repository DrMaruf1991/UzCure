"""No behaviour is keyed on the ENVIRONMENT label; one DEPLOYMENT_CLASS decision (ROOT S1/ENV-1).

Staging 2026-10-11 (scratchpad/staging-probes/S1-engine/before.txt): myrehab-staging-api-1 runs
ENVIRONMENT=development with DEPLOYMENT_CLASS unset. Every "is this a real deployment?" gate
fell back to its own reading of the label, so staging ran the unsigned 2026-10-03 draft policy
(hash 9a6f509c), skipped the LLM startup preflight ("skipped (local / test run)"), answered a
credentialed CORS preflight for http://localhost:3000, accepted unkeyed legacy artifact
signatures, and left the fixture validators inert. db87bbb (DEPLOYMENT_CLASS) and 04446a5
("deployed process refuses a development label") guarded nothing because both waited for a
signal the deploy never set and fell back to the label when it was absent.

The invariants:
  1. `real_deployment()` is a bool and the only answer: staging/production are real, an
     undeclared class is real (fail closed); only a declared local/test process is not.
  2. `Settings` refuses to start without DEPLOYMENT_CLASS.
  3. No module reads the ENVIRONMENT label for a decision. The label survives only where it is
     validated (`Settings.validate_environment`), where a real class refuses a development label
     (`Settings._refuse_development_label_when_deployed`), and where /health reports it
     (`config_contract.attestation`).
  4. Unsigned or draft policy bundles are evaluated only by a declared local/test process.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"

# (path relative to the repository, enclosing function) where the label may be read.
ALLOWED = {
    ("app/core/config.py", "validate_environment"),
    ("app/core/config.py", "_refuse_development_label_when_deployed"),
    ("app/core/config_contract.py", "attestation"),
}


def _label_reads(path: Path) -> list[tuple[int, str]]:
    """Every read of the ENVIRONMENT label in one module, with its enclosing function."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []

    def visit(node: ast.AST, function: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            function = node.name
        if isinstance(node, ast.Constant) and node.value == "ENVIRONMENT":
            found.append((node.lineno, function))
        elif isinstance(node, ast.Attribute) and node.attr == "ENVIRONMENT":
            found.append((node.lineno, function))
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(tree, "<module>")
    return found


def test_no_module_gates_on_the_environment_label():
    offenders = []
    for path in sorted(APP.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        for line, function in _label_reads(path):
            if (rel, function) not in ALLOWED:
                offenders.append(f"{rel}:{line} ({function})")
    assert offenders == [], (
        "These read the ENVIRONMENT label; a real-deployment decision reads "
        "app.core.deployment_class.real_deployment() only:\n  " + "\n  ".join(offenders)
    )


@pytest.mark.parametrize(
    ("declared", "real"),
    [("staging", True), ("production", True), ("", True), (None, True), ("local", False), ("test", False)],
)
def test_one_real_deployment_decision(monkeypatch, declared, real):
    from app.core.deployment_class import real_deployment

    if declared is None:
        monkeypatch.delenv("DEPLOYMENT_CLASS", raising=False)
    else:
        monkeypatch.setenv("DEPLOYMENT_CLASS", declared)
    assert real_deployment() is real


@pytest.mark.parametrize("label", ["development", "test", "staging", "production"])
def test_the_label_never_changes_the_decision(monkeypatch, label):
    from app.core.deployment_class import real_deployment

    monkeypatch.setenv("ENVIRONMENT", label)
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    assert real_deployment() is True
    monkeypatch.setenv("DEPLOYMENT_CLASS", "test")
    assert real_deployment() is False


def test_a_process_without_a_deployment_class_refuses_to_start(monkeypatch):
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.delenv("DEPLOYMENT_CLASS", raising=False)
    with pytest.raises(ValidationError, match="DEPLOYMENT_CLASS is not set"):
        Settings(_env_file=None)


def test_staging_with_the_development_label_refuses_to_start(monkeypatch):
    """The staging container as measured: ENVIRONMENT=development, now DEPLOYMENT_CLASS=staging."""
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    monkeypatch.setenv("ENVIRONMENT", "development")
    # Field values a real deployment accepts, so only the label is wrong.
    monkeypatch.setenv("DATABASE_URL", "postgresql://app:Zx9-not-a-placeholder@db:5432/myrehab_staging")
    monkeypatch.setenv("DB_SSLMODE", "require")
    with pytest.raises(ValidationError, match="development/test label"):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    ("declared", "permitted"),
    [(None, False), ("staging", False), ("production", False), ("local", True), ("test", True)],
)
def test_unsigned_policy_only_for_local_and_test(monkeypatch, declared, permitted):
    """None is staging as measured: ENVIRONMENT=development and no DEPLOYMENT_CLASS."""
    from app.features.plan_generation.infrastructure.configured_policy import unsigned_policy_permitted

    monkeypatch.setenv("ENVIRONMENT", "development")  # the staging label; it must not matter
    if declared is None:
        monkeypatch.delenv("DEPLOYMENT_CLASS", raising=False)
    else:
        monkeypatch.setenv("DEPLOYMENT_CLASS", declared)
    assert unsigned_policy_permitted() is permitted


def test_the_staging_draft_bundle_is_refused_on_staging(monkeypatch):
    """The exact bundle staging runs (2026-10-03 draft, hash 9a6f509c) under ENVIRONMENT=development."""
    import json

    from app.features.plan_generation.infrastructure import configured_policy
    from app.features.plan_generation.policy.bundle import PolicyBundleError
    from app.features.plan_generation.settings import get_plan_v2_settings

    draft = (ROOT / "policy_bundles/uzcure-rehab-policy-2026-10-03.staging.json").read_text(encoding="utf-8")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    settings = get_plan_v2_settings()
    monkeypatch.setattr(settings, "PLAN_V3_POLICY_BUNDLE", draft, raising=False)
    monkeypatch.setattr(settings, "PLAN_V3_APPROVED_POLICY_HASH", "", raising=False)
    with pytest.raises(PolicyBundleError):
        configured_policy.load_configured_policy()
    # Even with its own hash "approved", the draft metadata refuses.
    from app.features.plan_generation.policy.bundle import bundle_from_payload

    monkeypatch.setattr(
        settings, "PLAN_V3_APPROVED_POLICY_HASH", bundle_from_payload(json.loads(draft)).policy_hash(), raising=False
    )
    with pytest.raises(PolicyBundleError, match="unapproved"):
        configured_policy.load_configured_policy()


def test_legacy_unkeyed_signatures_are_refused_on_staging(monkeypatch):
    from app.core import config
    from app.features.plan_generation.application.pipeline import plan_body

    payload = {"plan": {"x": 1}}
    legacy = plan_body.legacy_artifact_signature(payload)
    monkeypatch.setattr(config.settings, "ARTIFACT_SIGNING_KEY", None, raising=False)
    monkeypatch.setattr(config.settings, "ENVIRONMENT", "development", raising=False)
    monkeypatch.setattr(config.settings, "DEPLOYMENT_CLASS", "staging", raising=False)
    assert plan_body.signature_matches(payload, legacy) is False
    # Staging as measured: no class declared on a process that started anyway.
    monkeypatch.setattr(config.settings, "DEPLOYMENT_CLASS", "", raising=False)
    assert plan_body.signature_matches(payload, legacy) is False
    monkeypatch.setattr(config.settings, "DEPLOYMENT_CLASS", "test", raising=False)
    assert plan_body.signature_matches(payload, legacy) is True


def test_the_paid_call_gate_is_open_on_staging_and_closed_locally(monkeypatch):
    from app.features.plan_generation.infrastructure import real_api_gate

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("REAL_API_GATE", raising=False)
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    assert real_api_gate.closed_reason() is None
    monkeypatch.delenv("DEPLOYMENT_CLASS")
    assert real_api_gate.closed_reason() is None  # undeclared is real: no flag needed on staging
    monkeypatch.setenv("DEPLOYMENT_CLASS", "local")
    assert real_api_gate.closed_reason() == "gate_off"


def test_the_staging_candidate_runs_on_staging_only_once_signed(monkeypatch):
    """policy_bundles/uzcure-rehab-policy-2026-10-11.staging.candidate.json: the running staging
    contract plus generation_mode clinician_draft_with_review. As shipped (approver PENDING) a
    real deployment refuses it; with an approver and its own hash approved it loads, and its
    execution contract makes doctor proposals."""
    import json

    from app.features.plan_generation.infrastructure import configured_policy
    from app.features.plan_generation.policy.bundle import PolicyBundleError, bundle_from_payload
    from app.features.plan_generation.policy.execution_contract import ExecutionContract
    from app.features.plan_generation.settings import get_plan_v2_settings

    payload = json.loads(
        (ROOT / "policy_bundles/uzcure-rehab-policy-2026-10-11.staging.candidate.json").read_text(encoding="utf-8")
    )
    settings = get_plan_v2_settings()
    monkeypatch.setenv("DEPLOYMENT_CLASS", "staging")
    # The shipped bundle is now signed (8558ed0) and loads; the refusal is proven on the same
    # bundle carrying the PENDING approver it shipped with before it was signed.
    pending = "PENDING owner approval: replace with the approving clinician's full name"
    for approver, loads in ((pending, False), (payload["approved_by"], True)):
        signed = {**payload, "approved_by": approver}
        bundle = bundle_from_payload(signed)
        monkeypatch.setattr(settings, "PLAN_V3_POLICY_BUNDLE", json.dumps(signed), raising=False)
        monkeypatch.setattr(settings, "PLAN_V3_APPROVED_POLICY_HASH", bundle.policy_hash(), raising=False)
        if loads:
            assert configured_policy.load_configured_policy().policy_hash() == bundle.policy_hash()
            assert ExecutionContract.from_bundle(bundle).doctor_proposals is True
        else:
            with pytest.raises(PolicyBundleError, match="unapproved"):
                configured_policy.load_configured_policy()
