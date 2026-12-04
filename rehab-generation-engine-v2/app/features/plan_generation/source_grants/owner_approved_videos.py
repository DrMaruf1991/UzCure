"""The owner's delivery-rights decision for the UzCure registry exercise videos (STAGING ONLY).

Owner decision, 2026-10-10 (AskUserQuestion, exact choice "Yes, staging only
(Recommended)"): the 959 owner-approved UzCure registry exercise videos may be
stored on the server, used commercially in UzCure and shown to doctors and
their patients, on STAGING only. Production is NOT granted.

Root this answers (staging jobs 8b29f360, bdd24020, 092c21f0, 100cedf4,
2026-10-10). The owner's content approval (host
app/scripts/record_owner_video_approval.py, authority ``owner_decision``)
passed the reviewed-media gate. But engine 15f304e admits a reviewed video
into a plan only as a server-managed native object. That needs current
storage/commercial/redistribution rights, a registered managed object and a
configured private store. None of those existed (0 video grants; the 2026-10-09
manifest owner_approved.py says "Not approved: ... any media"), so every
reviewed exercise was refused NATIVE_MEDIA_STORAGE_UNAVAILABLE and reached the
plan with no video.

Why this is NOT a migration. Migrations run at every boot, production
included, and the evaluator has no notion of deployment. The grant is
therefore staging-scoped by WHERE ITS ROWS EXIST: only
app/scripts/provision_staging_video_rights.py writes them. That script refuses
any process declared production and any database that is not a ``*_staging``
database, and the staging deploy is its only caller.

Scope is exactly:
- one dataset-level ``source`` grant for ``uzcure-registry/exercise-videos``;
- one byte-bound ``resource`` grant per eligible registry row. The resource is
  that row's exact canonical address digest and its measured file sha256,
  with resource_version ``sha256:<content>``. A changed file, a changed address
  or a withdrawn owner approval is not covered.
Actions: STORAGE, COMMERCIAL_USE, REDISTRIBUTION. Use scopes: clinic
(catalogue registration and review playback), plan and case (worker adoption,
the Doctor's preview/confirmation, patient playback). Nothing else: no
automated access, no AI/RAG, no translation, no embeddings, no training.

Eligible row: active, ``video_status == "verified"``, a video address, and a
recorded owner_decision APPROVAL that names the row's current file, address
and exercise text (registry_media_authority.matching_content_review). A row a
clinician decided about keeps that clinician's decision and is not part of
this grant.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Iterable

from app.features.plan_generation.domain.source_permissions import (
    ActionPermission,
    AuthorityEvidence,
    GrantScope,
    OWNER,
    PermissionAction as A,
    PermissionGrant,
    PermissionObligations,
)

DECIDED_AT = datetime(2026, 10, 10, tzinfo=timezone.utc)
DECISION_TEXT = (
    "Owner, 2026-10-10 (AskUserQuestion, choice 'Yes, staging only (Recommended)'): "
    "delivery rights for the 959 owner-approved UzCure registry exercise videos on STAGING ONLY: "
    "server storage, commercial use in UzCure, and display to doctors and their patients. "
    "Production is NOT granted."
)
DEPLOYMENT = "staging"
MANIFEST_PATH = "app/features/plan_generation/source_grants/owner_approved_videos.py"
SOURCE_ID = "uzcure-registry"
DATASET_ID = "exercise-videos"
ACTIONS = (A.STORAGE, A.COMMERCIAL_USE, A.REDISTRIBUTION)
USE_SCOPES = frozenset({"clinic", "plan", "case"})
#: The owner approval this decision extends (record_owner_video_approval.AUTHORITY).
CONTENT_AUTHORITY = "owner_decision"


def manifest() -> dict:
    """The decision as canonical data; its digest is the evidence on every row."""
    return {
        "contract": "owner_approved_videos/1",
        "decided_at": DECIDED_AT.isoformat(),
        "decided_by": OWNER,
        "decision": DECISION_TEXT,
        "deployment": DEPLOYMENT,
        "source_id": SOURCE_ID,
        "dataset_id": DATASET_ID,
        "actions": [a.value for a in ACTIONS],
        "use_scopes": sorted(USE_SCOPES),
        "eligible_rows": "active, video_status=verified, current owner_decision content approval",
    }


def manifest_sha256() -> str:
    data = json.dumps(manifest(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def stable_id(*parts: str) -> str:
    """Deterministic UUID-shaped id, so provisioning is idempotent."""
    h = hashlib.sha256(("owner-approved-videos:" + manifest_sha256() + ":" + "|".join(parts)).encode()).hexdigest()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def _grant(layer: str, scope: GrantScope) -> PermissionGrant:
    return PermissionGrant(
        grant_id=stable_id("grant", layer, scope.source_id, scope.dataset_id,
                           scope.resource_id or "", scope.content_sha256 or ""),
        revision=1,
        layer=layer,
        scope=scope,
        state="approved",
        issued_at=DECIDED_AT,
        valid_from=DECIDED_AT,
        authority=AuthorityEvidence(
            basis="owner_decision",
            evidence_reference=MANIFEST_PATH + " (" + DECISION_TEXT + ")",
            evidence_sha256=manifest_sha256(),
            reviewed_by=OWNER,
            reviewed_at=DECIDED_AT,
        ),
        permissions=tuple(ActionPermission(action=a, effect="allow") for a in ACTIONS),
        obligations=PermissionObligations(allowed_use_scopes=USE_SCOPES),
    )


def eligible(row: Any) -> bool:
    """A row whose current file carries the owner's content approval."""
    from app.core.registry_media_authority import matching_content_review

    if not getattr(row, "is_active", False) or getattr(row, "video_status", None) != "verified":
        return False
    review = matching_content_review(row)
    return review is not None and review.get("authority") == CONTENT_AUTHORITY


def source_digest(video_url: str) -> str:
    """The canonical address digest every media reader computes (media_permissions)."""
    from app.features.plan_generation.infrastructure.media_permissions import canonical_source

    return canonical_source(video_url)[1]


def dataset_row() -> tuple[str, GrantScope, PermissionGrant]:
    scope = GrantScope(source_id=SOURCE_ID, dataset_id=DATASET_ID)
    return stable_id("resource", SOURCE_ID, DATASET_ID), scope, _grant("source", scope)


def video_row(row: Any) -> tuple[str, GrantScope, PermissionGrant]:
    """(resource row id, exact byte-bound scope, resource grant) for one eligible registry row."""
    scope = GrantScope(
        source_id=SOURCE_ID, dataset_id=DATASET_ID, resource_id=str(row.exercise_id),
        resource_version="sha256:" + row.video_content_sha256,
        source_uri_sha256=source_digest(row.video_url), content_sha256=row.video_content_sha256,
    )
    return (stable_id("resource", SOURCE_ID, DATASET_ID, scope.resource_id, scope.content_sha256),
            scope, _grant("resource", scope))


def owner_rows(rows: Iterable[Any]) -> list[tuple[str, GrantScope, PermissionGrant]]:
    """The dataset grant followed by one resource grant per eligible row, in exercise order."""
    out = [dataset_row()]
    out.extend(video_row(r) for r in sorted(rows, key=lambda r: str(r.exercise_id)) if eligible(r))
    return out
