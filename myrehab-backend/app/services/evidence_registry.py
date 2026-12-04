"""Evidence registry — wiring a schema that was built, migrated, and never used.

v7 section 9 requires a specialty evidence profile of "at least 5-6
high-authority international/specialty-society sources where such authorities
exist", tracking "source/version/scope/superseded status/applicability".
Section 28 requires freshness and supersession. Section 25A requires a
claim-evidence graph so generated plan elements trace to what supported them.

WHAT WAS ALREADY THERE

`specialty_evidence_sources` and `content_evidence_links` exist with exactly the
right columns — organization, version, publication_date, jurisdiction_scope,
applicability, superseded, superseded_by_id, verification_status, verified_at,
last_checked_at, agreement_status. They were created by migration
v1062_doctor_specialty_authority.

    grep SpecialtyEvidenceSource app/  ->  the model file, models/__init__,
                                           and the migration. Nothing else.
    SELECT COUNT(*)                    ->  0 and 0

Schema deployed, correct, and dead: no producer, no consumer, no rows. So
MyHub's specialty personalisation had no registry behind it at all.

THE RULE THAT SHAPES THIS SERVICE

Nothing here invents a source. Naming a cardiology guideline with a version and
a publication date that nobody verified would put fabricated authority behind
clinical personalisation — the single worst thing this module could do. Every
function either records what a curator supplies, or reports what is missing.
`specialty_coverage` says "cardiology has 2 of the 5 sources v7 expects"; it
does not helpfully produce three more.

SUPERSESSION NEVER REWRITES CARE

v7 section 28: "Never silently rewrite an existing patient plan because guidance
changed; clinically material changes enter clinician review."

So `supersede` marks the source and RETURNS the content that was resting on it.
It does not touch that content. `content_needing_review` derives the same list
from the data rather than storing a flag that could drift out of step with the
supersession it describes.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.specialty_evidence_source import ContentEvidenceLink, SpecialtyEvidenceSource

logger = logging.getLogger(__name__)

# v7 section 9: "at least 5-6 high-authority sources ... WHERE SUCH AUTHORITIES
# EXIST". The floor is what we report against; the caveat is why falling short is
# reported rather than treated as a failure — some subspecialties genuinely have
# fewer authoritative bodies.
SPECIALTY_SOURCE_FLOOR = 5

# How long a source may go unchecked before its freshness is unknown. Not a
# statement that it IS stale — only that nobody has looked recently.
DEFAULT_STALE_DAYS = 180

VERIFICATION_PENDING = "pending"
VERIFICATION_VERIFIED = "verified"
VERIFICATION_REJECTED = "rejected"

AGREEMENT_SINGLE = "single_source"
AGREEMENT_CONCORDANT = "concordant"
AGREEMENT_CONFLICTING = "conflicting"


class EvidenceRegistryError(ValueError):
    """A refused registry operation."""


def register_source(
    db: Session,
    *,
    specialty: str,
    organization: str,
    title: str,
    source_type: str,
    jurisdiction_scope: str,
    version: str,
    source_url: str,
    applicability: str,
    subspecialty: str | None = None,
    publication_date=None,
    updated_date=None,
    source_identifier: str | None = None,
    original_language: str = "en",
    available_locales: list[str] | None = None,
) -> SpecialtyEvidenceSource:
    """Record a source a curator has supplied.

    Every field v7 asks to track is required rather than optional: a source
    without an organisation, a version, a scope or a statement of applicability
    is not an authority, it is a link. Enforcing that here is what stops the
    registry filling with unusable entries.

    Lands as `pending` verification. A source nobody has checked must not be
    indistinguishable from one that was.
    """
    for name, value in (
        ("specialty", specialty),
        ("organization", organization),
        ("title", title),
        ("source_type", source_type),
        ("jurisdiction_scope", jurisdiction_scope),
        ("version", version),
        ("source_url", source_url),
        ("applicability", applicability),
    ):
        if not value or not str(value).strip():
            raise EvidenceRegistryError(
                f"{name} is required: a source without it cannot be judged applicable"
            )

    existing = (
        db.query(SpecialtyEvidenceSource)
        .filter(
            SpecialtyEvidenceSource.specialty == specialty,
            SpecialtyEvidenceSource.source_url == source_url,
            SpecialtyEvidenceSource.version == version,
        )
        .first()
    )
    if existing is not None:
        return existing

    row = SpecialtyEvidenceSource(
        specialty=specialty,
        subspecialty=subspecialty,
        organization=organization,
        title=title,
        source_type=source_type,
        publication_date=publication_date,
        updated_date=updated_date,
        jurisdiction_scope=jurisdiction_scope,
        version=version,
        source_url=source_url,
        source_identifier=source_identifier,
        applicability=applicability,
        original_language=original_language,
        available_locales=available_locales or [],
        superseded=False,
        verification_status=VERIFICATION_PENDING,
    )
    db.add(row)
    db.flush()
    return row


def verify_source(
    db: Session, *, source: SpecialtyEvidenceSource, actor_id: int, verified: bool = True
) -> SpecialtyEvidenceSource:
    """Record that a human checked this source is what it claims to be."""
    source.verification_status = VERIFICATION_VERIFIED if verified else VERIFICATION_REJECTED
    source.verified_by_user_id = actor_id
    source.verified_at = datetime.now(timezone.utc)
    source.last_checked_at = datetime.now(timezone.utc)
    db.flush()
    return source


def supersede(
    db: Session,
    *,
    old_source: SpecialtyEvidenceSource,
    new_source: SpecialtyEvidenceSource,
) -> list[ContentEvidenceLink]:
    """Mark a source superseded and RETURN what was resting on it.

    Deliberately returns rather than acts. v7 section 28 forbids silently
    rewriting care because guidance changed — the content linked to the old
    source enters clinician review, and this function's job is to say which
    content that is, not to edit it.
    """
    if old_source.id == new_source.id:
        raise EvidenceRegistryError("a source cannot supersede itself")
    old_source.superseded = True
    old_source.superseded_by_id = new_source.id
    old_source.last_checked_at = datetime.now(timezone.utc)
    db.flush()

    affected = (
        db.query(ContentEvidenceLink).filter(ContentEvidenceLink.source_id == old_source.id).all()
    )
    if affected:
        logger.info(
            "evidence_superseded source_id=%s replaced_by=%s content_needing_review=%s",
            old_source.id,
            new_source.id,
            len(affected),
        )
    return affected


def link_content(
    db: Session,
    *,
    content_type: str,
    content_id: int,
    source: SpecialtyEvidenceSource,
    evidence_context: str,
    agreement_status: str = AGREEMENT_SINGLE,
    comparison_note: str | None = None,
) -> ContentEvidenceLink:
    """Record that a piece of content rests on a source — the claim-evidence graph.

    `evidence_context` is required: a link that does not say WHAT the source
    supports is not traceability, it is a citation. `agreement_status` allows
    `conflicting`, because v7 requires disagreement between authorities to be
    preserved rather than averaged into a false consensus.
    """
    if not evidence_context or not evidence_context.strip():
        raise EvidenceRegistryError(
            "evidence_context is required: a link must say what the source supports"
        )
    if agreement_status == AGREEMENT_CONFLICTING and not (comparison_note or "").strip():
        raise EvidenceRegistryError(
            "a conflicting link must record what the disagreement is, or the conflict is lost"
        )

    existing = (
        db.query(ContentEvidenceLink)
        .filter(
            ContentEvidenceLink.content_type == content_type,
            ContentEvidenceLink.content_id == content_id,
            ContentEvidenceLink.source_id == source.id,
        )
        .first()
    )
    if existing is not None:
        return existing

    row = ContentEvidenceLink(
        content_type=content_type,
        content_id=content_id,
        source_id=source.id,
        evidence_context=evidence_context.strip(),
        agreement_status=agreement_status,
        comparison_note=(comparison_note or None),
    )
    db.add(row)
    db.flush()
    return row


def evidence_for_content(db: Session, *, content_type: str, content_id: int) -> list[dict]:
    """What this content rests on, and whether any of it has moved on."""
    rows = (
        db.query(ContentEvidenceLink, SpecialtyEvidenceSource)
        .join(
            SpecialtyEvidenceSource,
            SpecialtyEvidenceSource.id == ContentEvidenceLink.source_id,
        )
        .filter(
            ContentEvidenceLink.content_type == content_type,
            ContentEvidenceLink.content_id == content_id,
        )
        .all()
    )
    return [
        {
            "source_id": source.id,
            "organization": source.organization,
            "title": source.title,
            "version": source.version,
            "publication_date": (
                source.publication_date.isoformat() if source.publication_date else None
            ),
            "jurisdiction_scope": source.jurisdiction_scope,
            "applicability": source.applicability,
            "verification_status": source.verification_status,
            "superseded": bool(source.superseded),
            "superseded_by_id": source.superseded_by_id,
            "evidence_context": link.evidence_context,
            "agreement_status": link.agreement_status,
            "comparison_note": link.comparison_note,
            # The reader needs this without having to reason about it.
            "needs_review": is_withdrawn(source),
            "withdrawn_reason": withdrawn_reason(source),
        }
        for link, source in rows
    ]


def is_withdrawn(source: SpecialtyEvidenceSource) -> bool:
    """Whether a source is no longer something to rest care on.

    Two different events land here, and collapsing them would be wrong in
    opposite directions:

        SUPERSEDED  replaced by a newer revision. What it said was reasonable
                    for its time.

        REJECTED    checked and found not to be what it claimed, or retracted
                    by its publisher. What it said may have been wrong all
                    along -- which makes content resting on it MORE urgent to
                    review, not less.

    Both mean "do not offer this as current"; `withdrawn_reason` keeps them
    distinguishable for whoever does the review.

    PENDING is deliberately NOT withdrawn. Nobody has checked it yet, which is
    reported honestly as its status rather than treated as a verdict either way.
    """
    return bool(source.superseded) or source.verification_status == VERIFICATION_REJECTED


def withdrawn_reason(source: SpecialtyEvidenceSource) -> str | None:
    """Why a source is withdrawn, or None if it still stands.

    Rejection is reported ahead of supersession: if a source was both replaced
    and then found to be wrong, the wrongness is the more urgent fact.
    """
    if source.verification_status == VERIFICATION_REJECTED:
        return "rejected"
    if source.superseded:
        return "superseded"
    return None


def specialty_profile(
    db: Session, *, specialty: str, include_withdrawn: bool = False
) -> list[dict]:
    """The sources backing a specialty's personalisation.

    Withdrawn sources are excluded by default. A rejected source appearing in
    this list would read as backing the specialty, which is the opposite of
    what rejecting it meant.
    """
    q = db.query(SpecialtyEvidenceSource).filter(SpecialtyEvidenceSource.specialty == specialty)
    if not include_withdrawn:
        q = q.filter(
            SpecialtyEvidenceSource.superseded.is_(False),
            SpecialtyEvidenceSource.verification_status != VERIFICATION_REJECTED,
        )
    rows = q.order_by(SpecialtyEvidenceSource.organization.asc()).all()
    return [
        {
            "id": r.id,
            "organization": r.organization,
            "title": r.title,
            "source_type": r.source_type,
            "version": r.version,
            "jurisdiction_scope": r.jurisdiction_scope,
            "applicability": r.applicability,
            "verification_status": r.verification_status,
            "superseded": bool(r.superseded),
            "publication_date": r.publication_date.isoformat() if r.publication_date else None,
            "last_checked_at": r.last_checked_at.isoformat() if r.last_checked_at else None,
        }
        for r in rows
    ]


def specialty_coverage(db: Session) -> list[dict]:
    """Which specialties fall short of the source floor v7 expects.

    Reports the shortfall. Does not fill it — inventing sources to reach a
    number would defeat the purpose of having a registry at all.
    """
    rows = (
        db.query(SpecialtyEvidenceSource)
        .filter(SpecialtyEvidenceSource.superseded.is_(False))
        .all()
    )
    by_specialty: dict[str, list[SpecialtyEvidenceSource]] = defaultdict(list)
    for r in rows:
        by_specialty[r.specialty].append(r)

    out = []
    for specialty, sources in sorted(by_specialty.items()):
        verified = [s for s in sources if s.verification_status == VERIFICATION_VERIFIED]
        out.append(
            {
                "specialty": specialty,
                "total_sources": len(sources),
                "verified_sources": len(verified),
                "floor": SPECIALTY_SOURCE_FLOOR,
                "meets_floor": len(verified) >= SPECIALTY_SOURCE_FLOOR,
                "shortfall": max(0, SPECIALTY_SOURCE_FLOOR - len(verified)),
            }
        )
    return out


def stale_sources(db: Session, *, days: int = DEFAULT_STALE_DAYS) -> list[dict]:
    """Sources nobody has checked recently.

    This reports "unknown freshness", not "out of date". A guideline can be
    current for a decade; what is stale here is our knowledge of it.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    rows = (
        db.query(SpecialtyEvidenceSource)
        .filter(SpecialtyEvidenceSource.superseded.is_(False))
        .all()
    )
    out = []
    for r in rows:
        checked = r.last_checked_at
        if checked is not None and checked > cutoff:
            continue
        out.append(
            {
                "id": r.id,
                "specialty": r.specialty,
                "organization": r.organization,
                "title": r.title,
                "version": r.version,
                "last_checked_at": checked.isoformat() if checked else None,
                "never_checked": checked is None,
            }
        )
    return out


def content_needing_review(db: Session) -> list[dict]:
    """Content resting on a source that no longer stands.

    Derived from the data rather than stored as a flag, so it cannot drift out
    of step with the supersession it describes. This is the queue v7 means by
    "clinically material changes enter clinician review".
    """
    rows = (
        db.query(ContentEvidenceLink, SpecialtyEvidenceSource)
        .join(
            SpecialtyEvidenceSource,
            SpecialtyEvidenceSource.id == ContentEvidenceLink.source_id,
        )
        .filter(
            or_(
                SpecialtyEvidenceSource.superseded.is_(True),
                SpecialtyEvidenceSource.verification_status == VERIFICATION_REJECTED,
            )
        )
        .all()
    )
    return [
        {
            "content_type": link.content_type,
            "content_id": link.content_id,
            "source_id": source.id,
            "source_title": source.title,
            "reason": withdrawn_reason(source),
            "superseded_by_id": source.superseded_by_id,
            "evidence_context": link.evidence_context,
        }
        for link, source in rows
    ]
