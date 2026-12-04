"""Pure source-permission contracts; no grants, persistence, or legal verification.

Inputs must be complete, current server-owned snapshots from an authenticated
permission repository. Shape validation does not authenticate a reviewer or
prove legal rights. Browser attestations and provider metadata are not grants.
The caller selects actions/context; it must not accept them from an untrusted
request. This module does not authorize any existing runtime consumer by itself.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
import re
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic_core import PydanticSerializationError

Text = Annotated[str, Field(min_length=1, pattern=r"\S")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
PositiveId = Annotated[int, Field(gt=0)]

# Owner directive (O5, binding): NICE and PEDro automated ingestion is not approved.
# No grant, review or configuration can enable it; lifting the block is an owner
# decision recorded by changing this table in a reviewed commit, nowhere else.
OWNER_BLOCKED_SOURCES: dict[str, str] = {
    "nice": "NICE automated ingestion is not approved by the owner (O5).",
    "pedro": "PEDro automated ingestion is not approved by the owner (O5).",
}
OWNER_BLOCKED_HOSTS: tuple[str, ...] = ("nice.org.uk", "pedro.org.au")


def is_owner_blocked_source(identifier: str) -> bool:
    """True when a provider identifier names an owner-blocked source.

    Identifiers are `[a-z][a-z0-9_.-]*`; any dot/dash/underscore-separated token
    naming a blocked source matches ("nice", "nice.org.uk", "uk.nice.guidance",
    "pedro_trials"), while words merely containing it ("nicety") do not.
    """
    tokens = re.split(r"[._\-]+", str(identifier).strip().lower())
    return any(token in OWNER_BLOCKED_SOURCES for token in tokens)


def is_owner_blocked_host(host: str) -> bool:
    """True for an owner-blocked source's host or any of its subdomains."""
    name = str(host).strip().rstrip(".").lower()
    return any(name == blocked or name.endswith("." + blocked) for blocked in OWNER_BLOCKED_HOSTS)


class Contract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class PermissionAction(StrEnum):
    AUTOMATED_ACCESS = "automated_access"
    COMMERCIAL_USE = "commercial_use"
    AI_RAG = "ai_rag"
    STORAGE = "storage"
    EMBEDDINGS = "embeddings"
    TRANSLATION = "translation"
    REDISTRIBUTION = "redistribution"
    MODEL_TRAINING = "model_training"


class UsageContext(Contract):
    clinic_id: PositiveId | None = None
    patient_id: PositiveId | None = None
    job_id: Text | None = None
    plan_revision: Annotated[int, Field(ge=0)] | None = None
    exercise_fingerprint: Digest | None = None

    @model_validator(mode="after")
    def clinical_scope_requires_clinic(self):
        if (
            any(
                getattr(self, k) is not None
                for k in ("patient_id", "job_id", "plan_revision", "exercise_fingerprint")
            )
            and self.clinic_id is None
        ):
            raise ValueError("Clinical context requires an explicit clinic")
        return self


class PermissionRequest(Contract):
    source_id: Text
    dataset_id: Text
    resource_id: Text
    resource_version: Text
    source_uri_sha256: Digest
    content_sha256: Digest | None = None
    actions: frozenset[PermissionAction]
    context: UsageContext
    use_scope: Literal["plan", "case", "clinic", "shared"]
    processing_regions: frozenset[Text] = frozenset()
    recipient_regions: frozenset[Text] = frozenset()
    processor_id: Text | None = None
    fulfilled_attribution_ids: frozenset[Text] = frozenset()

    @model_validator(mode="after")
    def scoped_use_requires_clinic(self):
        if self.use_scope in {"plan", "case", "clinic"} and self.context.clinic_id is None:
            raise ValueError("Plan or clinic use requires an explicit clinic")
        if self.use_scope == "plan" and any(
            getattr(self.context, field) is None
            for field in ("patient_id", "job_id", "plan_revision")
        ):
            raise ValueError("Plan use requires patient, job and revision identity")
        if self.use_scope == "case" and (
            self.context.patient_id is not None
            or self.context.job_id is None
            or self.context.plan_revision is None
        ):
            raise ValueError("Case use requires an unlinked job and revision identity")
        return self


class GrantScope(Contract):
    source_id: Text
    dataset_id: Text
    resource_id: Text | None = None
    resource_version: Text | None = None
    source_uri_sha256: Digest | None = None
    content_sha256: Digest | None = None
    context: UsageContext = UsageContext()


OWNER = "owner"


class AuthorityEvidence(Contract):
    """Who decided, on what evidence.

    ``owner_decision`` is the platform owner's recorded licensing decision. Its
    evidence is a versioned manifest in the repository (path + sha256), applied
    only by a migration running as the table owner; ``reviewed_by`` is the
    literal ``"owner"``. No authenticated session can produce one: an admin's
    evidence always names the admin, and the insert policies require it.
    """

    basis: Literal["reviewed_terms", "contract", "delegated_ownership", "owner_decision"]
    evidence_reference: Text
    evidence_sha256: Digest
    reviewed_by: Text
    reviewed_at: AwareDatetime
    delegation_reference: Text | None = None

    @model_validator(mode="after")
    def delegation_is_explicit(self):
        if self.basis == "delegated_ownership" and not self.delegation_reference:
            raise ValueError("Delegated ownership needs a recorded delegation")
        if (self.basis == "owner_decision") != (self.reviewed_by == OWNER):
            raise ValueError("Only an owner decision is decided by the owner")
        return self


class ActionPermission(Contract):
    action: PermissionAction
    effect: Literal["allow", "deny", "unknown"]


class PermissionObligations(Contract):
    allowed_use_scopes: frozenset[Literal["plan", "case", "clinic", "shared"]]
    attribution_ids: frozenset[Text] = frozenset()
    allowed_processing_regions: frozenset[Text] | None = None
    allowed_recipient_regions: frozenset[Text] | None = None
    allowed_processors: frozenset[Text] | None = None


# A dataset rule may allow only use of bytes already fetched: grounding and
# storage. Never access, redistribution, translation, embeddings or training.
DATASET_RULE_ACTIONS = frozenset({
    PermissionAction.AI_RAG, PermissionAction.STORAGE, PermissionAction.COMMERCIAL_USE,
})


def content_addressed(request) -> bool:
    """The record's identity is its measured bytes: the version ends with the
    request's own content digest (``...json-sha256:<content_sha256>``)."""
    return request.content_sha256 is not None and request.resource_version.endswith(
        "json-sha256:" + request.content_sha256
    )


class PermissionGrant(Contract):
    grant_id: Text
    revision: PositiveId
    # dataset_rule: a reviewed rule standing in for the record-exact resource
    # layer, for content-addressed records of one dataset only (see
    # content_addressed). Every use is still evaluated and recorded per record
    # with its exact content digest; revoking the rule stops all later use.
    layer: Literal["source", "resource", "dataset_rule"]
    scope: GrantScope
    state: Literal["approved", "pending", "rejected", "revoked", "suspended"]
    issued_at: AwareDatetime
    valid_from: AwareDatetime
    expires_at: AwareDatetime | None = None
    authority: AuthorityEvidence | None = None
    permissions: tuple[ActionPermission, ...]
    obligations: PermissionObligations

    @model_validator(mode="after")
    def coherent_scope_and_actions(self):
        if self.layer == "dataset_rule":
            if any(getattr(self.scope, k) is not None for k in (
                "resource_id", "resource_version", "source_uri_sha256", "content_sha256",
            )):
                raise ValueError("A dataset rule covers a dataset, not one record")
            if any(p.effect == "allow" and p.action not in DATASET_RULE_ACTIONS
                   for p in self.permissions):
                raise ValueError("A dataset rule allows only grounding and storage of fetched bytes")
        if self.layer == "resource" and any(
            getattr(self.scope, k) is None
            for k in ("resource_id", "resource_version", "source_uri_sha256")
        ):
            raise ValueError("Resource grants require exact record, version and source identity")
        actions = [p.action for p in self.permissions]
        if len(actions) != len(set(actions)):
            raise ValueError("Duplicate or contradictory action entries")
        if self.expires_at is not None and self.expires_at <= self.valid_from:
            raise ValueError("Permission validity window must be positive")
        return self


class GrantReference(Contract):
    grant_id: Text
    revision: PositiveId


class PermissionDecision(Contract):
    state: Literal["allowed", "denied", "unknown", "expired", "revoked", "obligations_unmet"]
    reasons: tuple[str, ...]
    grant_references: tuple[GrantReference, ...] = ()
    unmet_obligations: tuple[str, ...] = ()
    recheck_at: AwareDatetime | None = None
    fingerprint: Digest


_ACCESS_ONLY = frozenset({PermissionAction.AUTOMATED_ACCESS, PermissionAction.COMMERCIAL_USE})


def _matches(scope: GrantScope, request: PermissionRequest) -> bool:
    if scope.source_id != request.source_id or scope.dataset_id != request.dataset_id:
        return False
    for name in ("resource_id", "resource_version", "source_uri_sha256", "content_sha256"):
        expected = getattr(scope, name)
        # Fetch admission can know record/version/address before the bytes.
        # The caller must evaluate again with measured bytes before content use.
        if (
            name == "content_sha256"
            and request.content_sha256 is None
            and request.actions <= _ACCESS_ONLY
        ):
            continue
        if expected is not None and expected != getattr(request, name):
            return False
    return all(
        value is None or value == getattr(request.context, name)
        for name, value in scope.context.model_dump().items()
    )


def _unmet(grant: PermissionGrant, request: PermissionRequest) -> set[str]:
    obligations = grant.obligations
    missing = set()
    if request.use_scope not in obligations.allowed_use_scopes:
        missing.add("use_scope_not_permitted")
    if not obligations.attribution_ids <= request.fulfilled_attribution_ids:
        missing.add("attribution_not_satisfied")
    for name in ("processing_regions", "recipient_regions"):
        allowed = getattr(obligations, "allowed_" + name)
        actual = getattr(request, name)
        if allowed is not None and (not actual or not actual <= allowed):
            missing.add(name + "_not_permitted")
    if (
        obligations.allowed_processors is not None
        and request.processor_id not in obligations.allowed_processors
    ):
        missing.add("processor_not_permitted")
    return missing


def _decision(state, reasons, *, request=None, grants=(), unmet=(), recheck_at=None):
    ordered = tuple(sorted(grants, key=lambda g: (g.grant_id, g.revision)))
    reasons = tuple(sorted(set(reasons)))
    unmet = tuple(sorted(set(unmet)))
    # Evidence never leaves this module. The digest changes with authority and
    # its effective state, not the wall clock between validity boundaries.
    material = {
        "contract": "source_permission/1",
        "state": state,
        "reasons": reasons,
        "request": request.model_dump() if request is not None else None,
        "grants": [g.model_dump() for g in ordered],
        "unmet": unmet,
    }

    # Normalize unordered collections and equivalent timezone representations.
    def canonical(value):
        if isinstance(value, datetime):
            return value.astimezone(timezone.utc).isoformat()
        if isinstance(value, dict):
            return {k: canonical(v) for k, v in sorted(value.items())}
        if isinstance(value, (list, tuple, frozenset)):
            return sorted(
                (canonical(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True)
            )
        return value

    fingerprint = hashlib.sha256(
        json.dumps(
            canonical(material), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()
    return PermissionDecision(
        state=state,
        reasons=reasons,
        grant_references=tuple(
            GrantReference(grant_id=g.grant_id, revision=g.revision) for g in ordered
        ),
        unmet_obligations=unmet,
        recheck_at=recheck_at,
        fingerprint=fingerprint,
    )


def evaluate_permission(
    request: PermissionRequest, grants: tuple[PermissionGrant, ...], *, now: datetime
) -> PermissionDecision:
    """Intersect current source/resource authority for every requested action.

    All applicable current grants constrain the operation; explicit denial wins.
    The repository must provide a complete current snapshot. This function can
    reject superseded versions present in that snapshot, not detect an omitted
    revocation or authenticate caller-supplied evidence. No persistence/IO here.

    Content use requires byte-bound resource authority. This is an operational
    identity rule, not a claim that law requires per-file human review. A
    reviewed ``dataset_rule`` provides it only for content-addressed records
    (the identity is the bytes); it is never manufactured from an unbound
    URL/version, and never for access.
    """
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        return _decision("unknown", ("timezone_aware_server_time_required",))
    try:
        if not isinstance(request, PermissionRequest) or not isinstance(grants, tuple):
            raise ValueError("Typed server-owned snapshots required")
        # model_copy/model_construct bypass Pydantic validation. Revalidate at
        # this authority boundary instead of trusting their nominal Python type.
        request = PermissionRequest.model_validate(request.model_dump(warnings="error"))
        validated = tuple(
            PermissionGrant.model_validate(g.model_dump(warnings="error"))
            for g in grants
            if isinstance(g, PermissionGrant)
        )
        if len(validated) != len(grants):
            raise ValueError("Malformed grant")
    except (ValueError, ValidationError, TypeError, PydanticSerializationError):
        return _decision("unknown", ("invalid_permission_snapshot",))
    if is_owner_blocked_source(request.source_id) or is_owner_blocked_source(request.dataset_id):
        # Before any grant is consulted: an approved grant cannot lift the block.
        return _decision("denied", ("owner_blocked_source",), request=request)
    if not request.actions:
        return _decision("unknown", ("requested_actions_required",), request=request)
    if request.content_sha256 is None and not request.actions <= _ACCESS_ONLY:
        return _decision("unknown", ("measured_content_hash_required",), request=request)

    versions = {}
    for grant in validated:
        key = (grant.grant_id, grant.revision)
        prior = versions.get(key)
        if prior is not None and prior != grant:
            return _decision("unknown", ("contradictory_grant_revision",), request=request)
        versions[key] = grant
    latest = {}
    for grant in versions.values():
        prior = latest.get(grant.grant_id)
        if prior is None or grant.revision > prior.revision:
            latest[grant.grant_id] = grant
    applicable = tuple(g for g in latest.values() if _matches(g.scope, request))
    reasons = set()
    states = set()
    unmet = set()
    boundaries = []
    if not any(g.layer == "source" for g in applicable):
        states.add("unknown")
        reasons.add("source_permission_missing")
    if not any(g.layer == "resource" for g in applicable):
        rules = [g for g in applicable if g.layer == "dataset_rule"]
        if not rules:
            states.add("unknown")
            reasons.add("resource_permission_missing")
        elif not content_addressed(request):
            states.add("unknown")
            reasons.add("dataset_rule_requires_content_address")
    for grant in applicable:
        if (
            grant.layer == "resource"
            and not request.actions <= _ACCESS_ONLY
            and grant.scope.content_sha256 is None
        ):
            states.add("unknown")
            reasons.add("resource_content_binding_required")
        for boundary in (
            grant.issued_at,
            grant.valid_from,
            grant.expires_at,
            grant.authority.reviewed_at if grant.authority else None,
        ):
            if boundary is not None and boundary > now:
                boundaries.append(boundary)
        if grant.state == "revoked":
            states.add("revoked")
            reasons.add("permission_revoked")
        elif grant.state in {"rejected", "suspended"}:
            states.add("denied")
            reasons.add("permission_" + grant.state)
        elif grant.state != "approved":
            states.add("unknown")
            reasons.add("permission_review_pending")
        if grant.issued_at > now:
            states.add("unknown")
            reasons.add("future_issued_snapshot")
        if grant.valid_from > now:
            states.add("unknown")
            reasons.add("permission_not_yet_effective")
        if grant.expires_at is not None and now >= grant.expires_at:
            states.add("expired")
            reasons.add("permission_expired")
        if grant.authority is None or grant.authority.reviewed_at > now:
            states.add("unknown")
            reasons.add("reviewed_authority_required")
        permissions = {p.action: p.effect for p in grant.permissions}
        for action in request.actions:
            effect = permissions.get(action, "unknown")
            if effect != "allow":
                states.add("denied" if effect == "deny" else "unknown")
                reasons.add(f"{grant.layer}:{action.value}:{effect}")
        unmet.update(_unmet(grant, request))
    if unmet:
        states.add("obligations_unmet")
    state = next(
        (
            s
            for s in ("revoked", "denied", "expired", "unknown", "obligations_unmet")
            if s in states
        ),
        "allowed",
    )
    return _decision(
        state,
        reasons,
        request=request,
        grants=applicable,
        unmet=unmet,
        recheck_at=min(boundaries) if boundaries else None,
    )
