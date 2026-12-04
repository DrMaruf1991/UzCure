"""Composition seam for worker state-machine tests with deliberately non-SQL sessions.

These tests replace the entire generation pipeline; they do not consume source
material. Real-session tests must use worker_source_use's real revision lookup.
This context conveys no grant and cannot open a permission repository.
"""
from app.features.plan_generation.domain.source_permissions import UsageContext
from app.features.plan_generation.infrastructure import retrieval_permissions


def patch_scripted_source_context(monkeypatch):
    def no_permission_repository():
        raise AssertionError("Scripted worker fixture must not authorize or consume source material")

    def context(db, *, job_id, patient_id, clinic_id, worker_attempt, session_factory):
        assert not hasattr(db, "query"), "Real sessions must retain the actual source-context read"
        return retrieval_permissions.PlanSourceUse(
            UsageContext(clinic_id=clinic_id, patient_id=patient_id, job_id=job_id, plan_revision=0),
            no_permission_repository,
            worker_attempt,
        )

    monkeypatch.setattr(retrieval_permissions, "worker_source_use", context)
