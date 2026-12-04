"""The platform owner's approved external evidence sources (versioned decision).

Owner decision, 2026-10-09: PubMed (NCBI E-utilities) and openFDA drug labels
are approved evidence sources; the operator holds NCBI_API_KEY and
OPENFDA_API_KEY. Applied only by migration v1210_owner_approved_sources, as
rows whose authority basis is ``owner_decision`` and whose evidence is this
manifest's digest. Revocation is a normal revision (state ``revoked``).

Scope is exactly:
- ACCESS to the three adapter operations the evidence retriever admits
  (retrieval_permissions.PUBMED_SEARCH, PUBMED_CURRENT_TYPES,
  OPENFDA_LABEL_SEARCH): a dataset-level source grant plus the record-exact
  adapter resource grant.
- Grounding and storage of the records those adapters return
  (pubmed/evidence-record, openfda/label-section, pubmed/exact-answer-cache):
  a dataset-level source grant plus a ``dataset_rule``. The rule applies only
  to content-addressed records; every use is still evaluated and recorded per
  record with its content digest.

Not approved: PMC open-access search, Wikimedia Commons and any media; those
keep requiring record-exact grants.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json

from app.features.plan_generation.domain.source_permissions import (
    ActionPermission,
    AuthorityEvidence,
    GrantScope,
    OWNER,
    PermissionAction as A,
    PermissionGrant,
    PermissionObligations,
)

DECIDED_AT = datetime(2026, 10, 9, tzinfo=timezone.utc)
MANIFEST_PATH = "app/features/plan_generation/source_grants/owner_approved.py"
TERMS = (
    "https://open.fda.gov/terms/",
    "https://www.ncbi.nlm.nih.gov/home/about/policies/",
    "https://www.ncbi.nlm.nih.gov/books/NBK25497/",
)

from app.features.plan_generation.infrastructure.retrieval_permissions import (
    OPENFDA_LABEL_SEARCH, PUBMED_CURRENT_TYPES, PUBMED_SEARCH,
)

# The adapter identities exactly as the retriever admits them (one source of
# truth; a changed adapter identity changes the manifest digest).
ADAPTERS = tuple(
    (i.source_id, i.dataset_id, i.resource_id, i.resource_version, i.source_url)
    for i in (PUBMED_SEARCH, PUBMED_CURRENT_TYPES, OPENFDA_LABEL_SEARCH)
)
RECORD_DATASETS = (
    ("pubmed", "evidence-record"),
    ("openfda", "label-section"),
    ("pubmed", "exact-answer-cache"),
)
ACCESS = (A.AUTOMATED_ACCESS, A.COMMERCIAL_USE)
USE = (A.AI_RAG, A.STORAGE, A.COMMERCIAL_USE)
USE_SCOPES = frozenset({"plan", "case"})


def manifest() -> dict:
    """The decision as canonical data; its digest is the evidence."""
    return {
        "contract": "owner_approved_sources/1",
        "decided_at": DECIDED_AT.isoformat(),
        "decided_by": OWNER,
        "terms": list(TERMS),
        "adapters": [list(a) + [[x.value for x in ACCESS]] for a in ADAPTERS],
        "record_datasets": [list(d) + [[x.value for x in USE]] for d in RECORD_DATASETS],
        "use_scopes": sorted(USE_SCOPES),
    }


def manifest_sha256() -> str:
    data = json.dumps(manifest(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _stable_id(*parts) -> str:
    """Deterministic UUID-shaped id, so the migration is idempotent."""
    h = hashlib.sha256(("owner-approved:" + manifest_sha256() + ":" + "|".join(parts)).encode()).hexdigest()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"


def _grant(layer, scope, actions) -> PermissionGrant:
    return PermissionGrant(
        grant_id=_stable_id("grant", layer, scope.source_id, scope.dataset_id, scope.resource_id or ""),
        revision=1,
        layer=layer,
        scope=scope,
        state="approved",
        issued_at=DECIDED_AT,
        valid_from=DECIDED_AT,
        authority=AuthorityEvidence(
            basis="owner_decision",
            evidence_reference=MANIFEST_PATH + " (owner decision 2026-10-09; terms: " + ", ".join(TERMS) + ")",
            evidence_sha256=manifest_sha256(),
            reviewed_by=OWNER,
            reviewed_at=DECIDED_AT,
        ),
        permissions=tuple(ActionPermission(action=a, effect="allow") for a in actions),
        obligations=PermissionObligations(allowed_use_scopes=USE_SCOPES),
    )


def owner_rows() -> list[tuple[str, GrantScope, PermissionGrant]]:
    """(resource_id, resource scope, grant) for every approved grant.

    Each grant is a validated domain object: an incoherent grant cannot be
    written. Dataset-level grants share their dataset's resource row.
    """
    rows = []
    for source_id, dataset_id, resource_id, version, url in ADAPTERS:
        dataset = GrantScope(source_id=source_id, dataset_id=dataset_id)
        exact = GrantScope(
            source_id=source_id, dataset_id=dataset_id, resource_id=resource_id,
            resource_version=version, source_uri_sha256=hashlib.sha256(url.encode()).hexdigest(),
        )
        rows.append((_stable_id("resource", source_id, dataset_id), dataset, _grant("source", dataset, ACCESS)))
        rows.append((_stable_id("resource", source_id, dataset_id, resource_id), exact,
                     _grant("resource", exact, ACCESS)))
    for source_id, dataset_id in RECORD_DATASETS:
        dataset = GrantScope(source_id=source_id, dataset_id=dataset_id)
        resource = _stable_id("resource", source_id, dataset_id)
        rows.append((resource, dataset, _grant("source", dataset, USE)))
        rows.append((resource, dataset, _grant("dataset_rule", dataset, USE)))
    return rows
