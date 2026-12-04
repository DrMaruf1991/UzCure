"""Re-sign stored plan artifacts with ARTIFACT_SIGNING_KEY (audit R8).

Before R8 a plan artifact was "signed" with an unkeyed sha256 that anyone with
database write access could recompute. Staging/production now accept only the
keyed ``hs256v1:`` form, so artifacts stored before the change must be
re-signed once. A stored value is re-signed ONLY when the legacy hash of the
content as it is stored now equals the stored signature: a mismatch means the
content changed after signing, and it is reported and left untouched.

Covered:
  * plan_generation_jobs.result_json / original_result_json
    ``__meta.artifact.artifact_signature`` (EncryptedJSON; read and written
    through the ORM so encryption at rest is applied, never raw SQL JSON).
  * rehab_plans.ai_raw_response ``__delivery_approval.content_signature``
    (verified against the delivery view rebuilt from the persisted rows, the
    same view the delivery guard checks) and its ``pipeline_artifact_signature``
    when it carried a legacy signature that this run re-signed.

Dry run by default; ``--apply`` writes, one ``audit_logs`` row per change in
the same transaction. Idempotent: a valid ``hs256v1:`` value is unchanged.

    python -m app.scripts.resign_plan_artifacts [--apply]
"""

from __future__ import annotations

import argparse
import copy
import hmac
import json
from collections import Counter
from typing import Any

from sqlalchemy.orm import Session

from app.features.plan_generation.application.pipeline.plan_body import (
    SIGNATURE_SCHEME,
    keyed_artifact_signature,
    legacy_artifact_signature,
)
from app.models.audit_log import AuditLog

EVENT = "plan.artifact_signature.resign"
CONTRACT = "plan-artifact-resign/v1"


def classify(payload: dict[str, Any], stored: Any, key: bytes) -> tuple[str, str | None]:
    """('resign', new) | ('unchanged', None) | ('mismatch', None) | ('unsigned', None)."""
    if not isinstance(stored, str) or not stored:
        return "unsigned", None
    if stored.startswith(SIGNATURE_SCHEME):
        ok = hmac.compare_digest(keyed_artifact_signature(payload, key), stored)
        return ("unchanged" if ok else "mismatch"), None
    if hmac.compare_digest(legacy_artifact_signature(payload), stored):
        return "resign", keyed_artifact_signature(payload, key)
    return "mismatch", None


def _audit(db: Session, *, resource_type: str, resource_id: Any, field: str, before: str, after: str) -> None:
    db.add(
        AuditLog(
            event_type=EVENT,
            actor_id=None,
            actor_role="maintenance",
            resource_type=resource_type,
            resource_id=str(resource_id),
            action="resign",
            detail=json.dumps(
                {"field": field, "signature_before": before, "signature_after": after, "contract": CONTRACT},
                sort_keys=True,
                separators=(",", ":"),
            ),
            success="true",
        )
    )


def resign_plan_artifacts(
    db: Session, *, key: bytes, apply: bool, persisted_phases: Any = None
) -> dict[str, Any]:
    """Re-sign every valid legacy signature. `persisted_phases(plan_id, clinic_id)`
    defaults to the plan writer's own reader so the view matches delivery."""
    from app.features.plan_generation.infrastructure.plan_writer import (
        DELIVERY_APPROVAL_KEY,
        SqlPlanWriter,
        delivery_view,
    )
    from app.models.plan_generation_job import PlanGenerationJob
    from app.models.rehab_plan import RehabPlan

    if persisted_phases is None:
        writer = SqlPlanWriter(db, commit_on_write=False)

        def persisted_phases(plan_id: int, clinic_id: int) -> list[dict[str, Any]]:
            return writer._persisted_phases(plan_id=plan_id, clinic_id=clinic_id)

    counts: Counter[str] = Counter()
    mismatches: list[dict[str, Any]] = []
    remap: dict[str, str] = {}

    for job in db.query(PlanGenerationJob).all():
        for column in ("result_json", "original_result_json"):
            value = getattr(job, column)
            artifact = ((value or {}).get("__meta") or {}).get("artifact") if isinstance(value, dict) else None
            if not isinstance(artifact, dict):
                continue
            stored = artifact.get("artifact_signature")
            outcome, new = classify(artifact, stored, key)
            counts[f"artifact_{outcome}"] += 1
            if outcome == "mismatch":
                mismatches.append({"job_id": job.id, "field": f"{column}.__meta.artifact"})
            if outcome != "resign":
                continue
            remap[stored] = new
            updated = copy.deepcopy(value)
            updated["__meta"]["artifact"]["artifact_signature"] = new
            setattr(job, column, updated)  # new object: EncryptedJSON re-encrypts on flush
            _audit(db, resource_type="plan_generation_job", resource_id=job.id,
                   field=f"{column}.__meta.artifact.artifact_signature", before=stored, after=new)

    for plan in db.query(RehabPlan).filter(RehabPlan.ai_raw_response.isnot(None)).all():
        raw = plan.ai_raw_response
        block = raw.get(DELIVERY_APPROVAL_KEY) if isinstance(raw, dict) else None
        if not isinstance(block, dict):
            continue
        stored = block.get("content_signature")
        view = delivery_view(
            subject=block.get("subject") or {},
            media_bindings=block.get("media_bindings") or [],
            phases=persisted_phases(plan.id, plan.clinic_id),
            verdict=str(block.get("verdict") or ""),
            signature=str(stored or ""),
            approval_state="APPROVED",
            approved_by=block.get("approved_by"),
            approved_at=block.get("approved_at"),
            legacy_signed_rules=(block.get("monitoring") or []) if "monitoring" in block else None,
        )
        outcome, new = classify(view, stored, key)
        counts[f"approval_{outcome}"] += 1
        if outcome == "mismatch":
            mismatches.append({"plan_id": plan.id, "field": f"{DELIVERY_APPROVAL_KEY}.content_signature"})
        new_block = dict(block)
        if outcome == "resign":
            new_block["content_signature"] = new
            _audit(db, resource_type="rehab_plan", resource_id=plan.id,
                   field=f"{DELIVERY_APPROVAL_KEY}.content_signature", before=stored, after=new)
        pipeline_sig = block.get("pipeline_artifact_signature")
        if outcome != "mismatch" and isinstance(pipeline_sig, str) and pipeline_sig in remap:
            new_block["pipeline_artifact_signature"] = remap[pipeline_sig]
            counts["approval_pipeline_signature_resign"] += 1
            _audit(db, resource_type="rehab_plan", resource_id=plan.id,
                   field=f"{DELIVERY_APPROVAL_KEY}.pipeline_artifact_signature",
                   before=pipeline_sig, after=remap[pipeline_sig])
        if new_block != block:
            plan.ai_raw_response = {**raw, DELIVERY_APPROVAL_KEY: new_block}

    if apply:
        db.commit()
    else:
        db.rollback()
    return {"mode": "apply" if apply else "dry-run", "counts": dict(sorted(counts.items())), "mismatches": mismatches}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    args = parser.parse_args(argv)
    from app.core.config import settings

    secret = settings.ARTIFACT_SIGNING_KEY
    if secret is None:
        # Bootstrap runs this stage on every boot. Staging and production cannot reach here
        # without the key (config refuses to boot); a development boot signs unkeyed, so
        # there is nothing to re-sign and the stage must not stop that boot.
        print(json.dumps({"skipped": "ARTIFACT_SIGNING_KEY is not set; artifacts are signed unkeyed"}))
        return 0
    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        report = resign_plan_artifacts(db, key=secret.get_secret_value().encode("utf-8"), apply=args.apply)
    finally:
        db.close()
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
