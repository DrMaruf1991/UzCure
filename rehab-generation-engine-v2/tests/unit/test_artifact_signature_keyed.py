"""Audit R8: plan artifacts are signed with a keyed HMAC, verified in constant
time, and a staging/production deployment never signs or accepts the unkeyed
form. Also pins the re-sign maintenance script."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.features.plan_generation.application.candidate_delivery import DoctorApproval, may_deliver
from app.features.plan_generation.application.pipeline import plan_body
from app.features.plan_generation.application.pipeline.plan_body import (
    ArtifactSigningKeyMissing,
    artifact_signature,
    legacy_artifact_signature,
    signature_matches,
)

KEY = "k" * 40
ARTIFACT = {"plan": {"withheld": ["claim-1"]}, "disposition": "PROCEED", "approval_state": "APPROVED"}


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setattr(settings, "ARTIFACT_SIGNING_KEY", SecretStr(KEY), raising=False)


@pytest.fixture
def staging(monkeypatch):
    # S1/ENV-1: strictness follows DEPLOYMENT_CLASS; staging as measured keeps
    # its development label, which must not matter.
    monkeypatch.setattr(settings, "ENVIRONMENT", "development", raising=False)
    monkeypatch.setattr(settings, "DEPLOYMENT_CLASS", "staging", raising=False)


def test_keyed_signature_differs_from_unkeyed(keyed):
    signed = artifact_signature(ARTIFACT)
    assert signed.startswith("hs256v1:")
    assert signed.removeprefix("hs256v1:") != legacy_artifact_signature(ARTIFACT)
    assert signature_matches(ARTIFACT, signed)


def test_tampering_is_detected_and_attacker_cannot_recompute(keyed):
    signed = artifact_signature(ARTIFACT)
    tampered = {**ARTIFACT, "plan": {"withheld": []}}
    assert not signature_matches(tampered, signed)
    # What someone with only database access can compute is the unkeyed hash.
    assert not signature_matches(tampered, "hs256v1:" + legacy_artifact_signature(tampered))


def test_staging_without_key_refuses_to_sign(monkeypatch, staging):
    monkeypatch.setattr(settings, "ARTIFACT_SIGNING_KEY", None, raising=False)
    with pytest.raises(ArtifactSigningKeyMissing):
        artifact_signature(ARTIFACT)


def test_staging_rejects_legacy_form(keyed, staging):
    assert not signature_matches(ARTIFACT, legacy_artifact_signature(ARTIFACT))
    assert signature_matches(ARTIFACT, artifact_signature(ARTIFACT))


def test_development_without_key_keeps_legacy(monkeypatch):
    monkeypatch.setattr(settings, "ARTIFACT_SIGNING_KEY", None, raising=False)
    assert artifact_signature(ARTIFACT) == legacy_artifact_signature(ARTIFACT)
    assert signature_matches(ARTIFACT, legacy_artifact_signature(ARTIFACT))


def test_may_deliver_rejects_legacy_signature_in_staging(keyed, staging):
    artifact = {**ARTIFACT, "artifact_signature": legacy_artifact_signature(ARTIFACT)}
    approval = DoctorApproval(doctor_id=1, artifact_signature=artifact["artifact_signature"], approved_at="x")
    decision = may_deliver(artifact, approval)
    assert "the artifact does not match its own signature" in decision.reasons


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_settings_boot_guard_requires_key(environment):
    from tests.unit.test_startup_secret_guards import _make_settings

    with pytest.raises(Exception, match="ARTIFACT_SIGNING_KEY is required"):
        _make_settings(ENVIRONMENT=environment, DEPLOYMENT_CLASS=environment, ARTIFACT_SIGNING_KEY="")


def test_settings_rejects_short_key_and_accepts_long_one():
    from tests.unit.test_startup_secret_guards import _make_settings

    with pytest.raises(Exception, match="at least 32 bytes"):
        _make_settings(ARTIFACT_SIGNING_KEY="short")
    assert _make_settings().ARTIFACT_SIGNING_KEY is not None


# ── re-sign script ──────────────────────────────────────────────────────────


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *_):
        return self

    def all(self):
        return list(self._rows)


class _Session:
    def __init__(self, jobs, plans):
        self.jobs, self.plans, self.added = jobs, plans, []
        self.committed = self.rolled_back = False

    def query(self, model):
        return _Query(self.jobs if model.__name__ == "PlanGenerationJob" else self.plans)

    def add(self, row):
        self.added.append(row)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


def _job(job_id, artifact):
    return SimpleNamespace(id=job_id, result_json={"__meta": {"artifact": artifact}}, original_result_json=None)


def test_resign_script_resigns_valid_legacy_and_refuses_tampered(monkeypatch):
    from app.scripts.resign_plan_artifacts import resign_plan_artifacts

    monkeypatch.setattr(settings, "ARTIFACT_SIGNING_KEY", None, raising=False)
    good = {**ARTIFACT, "artifact_signature": legacy_artifact_signature(ARTIFACT)}
    bad = {**ARTIFACT, "artifact_signature": legacy_artifact_signature(ARTIFACT)}
    bad["plan"] = {"withheld": []}  # edited after signing
    db = _Session([_job("good", good), _job("bad", bad)], [])

    report = resign_plan_artifacts(db, key=KEY.encode(), apply=True, persisted_phases=lambda *_: [])

    assert report["counts"] == {"artifact_mismatch": 1, "artifact_resign": 1}
    assert report["mismatches"] == [{"job_id": "bad", "field": "result_json.__meta.artifact"}]
    new = db.jobs[0].result_json["__meta"]["artifact"]["artifact_signature"]
    assert new == plan_body.keyed_artifact_signature(good, KEY.encode())
    assert db.jobs[1].result_json["__meta"]["artifact"]["artifact_signature"] == bad["artifact_signature"]
    assert len(db.added) == 1 and db.added[0].event_type == "plan.artifact_signature.resign"
    assert db.committed

    # Idempotent: a second run changes nothing.
    db.added.clear()
    again = resign_plan_artifacts(db, key=KEY.encode(), apply=True, persisted_phases=lambda *_: [])
    assert again["counts"] == {"artifact_mismatch": 1, "artifact_unchanged": 1}
    assert db.added == []


def test_resign_script_resigns_approval_block_and_dry_run_rolls_back(monkeypatch):
    from app.features.plan_generation.infrastructure.plan_writer import DELIVERY_APPROVAL_KEY, delivery_view
    from app.scripts.resign_plan_artifacts import resign_plan_artifacts

    monkeypatch.setattr(settings, "ARTIFACT_SIGNING_KEY", None, raising=False)
    subject = {"patient_id": 5, "clinic_id": 7}
    view = delivery_view(subject=subject, media_bindings=[], phases=[], verdict="proceed")
    old_pipeline = legacy_artifact_signature(ARTIFACT)
    block = {
        "content_signature": legacy_artifact_signature(view),
        "subject": subject,
        "media_bindings": [],
        "verdict": "proceed",
        "approved_by": 3,
        "approved_at": "2026-10-01T00:00:00",
        "pipeline_artifact_signature": old_pipeline,
    }
    plan = SimpleNamespace(id=11, clinic_id=7, ai_raw_response={DELIVERY_APPROVAL_KEY: block})
    job = _job("j", {**ARTIFACT, "artifact_signature": old_pipeline})
    db = _Session([job], [plan])

    report = resign_plan_artifacts(db, key=KEY.encode(), apply=True, persisted_phases=lambda *_: [])

    assert report["counts"]["approval_resign"] == 1
    assert report["counts"]["approval_pipeline_signature_resign"] == 1
    new_block = plan.ai_raw_response[DELIVERY_APPROVAL_KEY]
    assert new_block["content_signature"].startswith("hs256v1:")
    assert new_block["pipeline_artifact_signature"] == job.result_json["__meta"]["artifact"]["artifact_signature"]
    assert len(db.added) == 3

    dry = _Session([], [SimpleNamespace(id=12, clinic_id=7, ai_raw_response={DELIVERY_APPROVAL_KEY: dict(block)})])
    resign_plan_artifacts(dry, key=KEY.encode(), apply=False, persisted_phases=lambda *_: [])
    assert dry.rolled_back and not dry.committed
