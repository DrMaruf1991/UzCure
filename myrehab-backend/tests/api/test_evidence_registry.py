"""The evidence registry must not overstate what backs a clinical claim.

v7 sections 9, 25A and 28. The tables existed since v1062 with no producer and
no consumer; wiring them creates a specific set of ways to be wrong, and each
one below is a way the registry could lie about clinical authority:

  superseded guidance still returned      -> a plan cites advice that has been
     as current                              replaced, and looks well-sourced
                                             while doing it

  supersession rewrites live content      -> care changes underneath a patient
                                             because a document was updated,
                                             which v7 section 28 forbids
                                             outright

  a link with no context                  -> a citation masquerading as
                                             traceability; nobody can tell WHAT
                                             the source supported

  conflicting authorities flattened       -> genuine disagreement between
                                             societies read as consensus

  unverified sources counted as coverage  -> a specialty reports itself
                                             well-evidenced on links nobody
                                             checked

  a source too vague to judge             -> no version or scope means no way to
                                             know if it applies to this patient
                                             in this country

The registry deliberately holds no seeded sources. Naming a real guideline with
a version and date that nobody verified would put fabricated authority behind
clinical personalisation, so every source here is invented test data with
obviously fictional organisations.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from tests.fixture_schema import create_tables, drop_tables

os.environ.setdefault("SECRET_KEY", "test-only-secret-key-not-for-production-use!!")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_evidence_registry.db")
os.environ.setdefault("ENVIRONMENT", "test")

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.specialty_evidence_source import ContentEvidenceLink, SpecialtyEvidenceSource
from app.services import evidence_registry as service

engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, expire_on_commit=False
)

TEST_TABLES = [SpecialtyEvidenceSource.__table__, ContentEvidenceLink.__table__]


def setup_function():
    drop_tables(engine, TEST_TABLES)
    create_tables(engine, TEST_TABLES)


@pytest.fixture
def db():
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


def _source(db, *, specialty="cardiology", version="2020", org="Fictional Test Society", **kw):
    """A syntactically complete source. The organisation is deliberately fake."""
    params = dict(
        specialty=specialty,
        organization=org,
        title=f"{org} rehabilitation statement {version}",
        source_type="guideline",
        jurisdiction_scope="international",
        version=version,
        # The organisation is part of the URL because the registry dedupes on
        # (specialty, source_url, version) -- matching the DB unique constraint.
        # Two societies publishing in the same year are two sources, and a
        # fixture that gave them one URL would quietly merge them.
        source_url=f"https://example.invalid/{org.replace(chr(32), chr(45)).lower()}/{specialty}/{version}",
        applicability="adults in outpatient rehabilitation",
    )
    params.update(kw)
    return service.register_source(db, **params)


def _verify(db, source):
    return service.verify_source(db, source=source, actor_id=1)


# --------------------------------------------------------------------------
# Supersession: the registry stops recommending it, and care does not move
# --------------------------------------------------------------------------


def test_superseded_source_is_not_returned_as_current(db):
    old = _source(db, version="2020")
    new = _source(db, version="2024")
    service.supersede(db, old_source=old, new_source=new)

    current = service.specialty_profile(db, specialty="cardiology")
    versions = {s["version"] for s in current}
    assert versions == {"2024"}, "superseded guidance must not be offered as current"

    # Still reachable when explicitly asked for: superseding is not deleting,
    # and a plan written in 2021 needs its basis to remain inspectable.
    everything = service.specialty_profile(db, specialty="cardiology", include_withdrawn=True)
    assert {s["version"] for s in everything} == {"2020", "2024"}


def test_supersession_reports_affected_content_and_changes_none_of_it(db):
    """v7 section 28: guidance moving must never silently rewrite existing care."""
    old = _source(db, version="2020")
    new = _source(db, version="2024")
    link = service.link_content(
        db,
        content_type="plan_exercise",
        content_id=77,
        source=old,
        evidence_context="supports 20 minutes of moderate aerobic work",
    )
    before = (link.content_type, link.content_id, link.source_id, link.evidence_context)

    affected = service.supersede(db, old_source=old, new_source=new)

    assert [(a.content_type, a.content_id) for a in affected] == [("plan_exercise", 77)]

    # The link is untouched: same source, same context. Nothing was repointed at
    # the new document, because a person has not looked at it yet.
    db.refresh(link)
    assert (link.content_type, link.content_id, link.source_id, link.evidence_context) == before


def test_content_on_superseded_source_is_flagged_for_review(db):
    old = _source(db, version="2020")
    new = _source(db, version="2024")
    service.link_content(
        db,
        content_type="education_entry",
        content_id=5,
        source=old,
        evidence_context="supports the salt-restriction advice",
    )

    evidence = service.evidence_for_content(db, content_type="education_entry", content_id=5)
    assert evidence[0]["needs_review"] is False, "nothing to review before supersession"

    service.supersede(db, old_source=old, new_source=new)

    evidence = service.evidence_for_content(db, content_type="education_entry", content_id=5)
    assert evidence[0]["needs_review"] is True
    assert evidence[0]["superseded_by_id"] == new.id

    queue = service.content_needing_review(db)
    assert [(q["content_type"], q["content_id"]) for q in queue] == [("education_entry", 5)]


def test_review_queue_is_derived_so_it_cannot_drift(db):
    """The queue is computed from supersession state, not a stored flag.

    A stored flag can be set and then contradicted by a later change. Deriving
    it means an un-superseded source empties the queue automatically, with no
    second write to forget.
    """
    old = _source(db, version="2020")
    new = _source(db, version="2024")
    service.link_content(
        db,
        content_type="plan_exercise",
        content_id=9,
        source=old,
        evidence_context="supports the progression rate",
    )
    service.supersede(db, old_source=old, new_source=new)
    assert len(service.content_needing_review(db)) == 1

    # Reverse the supersession the way a curator correcting a mistake would.
    old.superseded = False
    old.superseded_by_id = None
    db.flush()
    assert service.content_needing_review(db) == []


def test_a_source_cannot_supersede_itself(db):
    src = _source(db)
    with pytest.raises(service.EvidenceRegistryError):
        service.supersede(db, old_source=src, new_source=src)
    assert src.superseded is False


# --------------------------------------------------------------------------
# Registration: a source too vague to judge is not a source
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "missing",
    ["organization", "version", "jurisdiction_scope", "applicability", "source_url", "title"],
)
def test_a_source_missing_a_judgement_field_is_refused(db, missing):
    """Each of these is what makes a source assessable for a given patient.

    Without a version you cannot tell which revision was followed; without a
    scope or applicability you cannot tell whether it covers this patient in
    this country. A record lacking them is a link, not an authority.
    """
    with pytest.raises(service.EvidenceRegistryError):
        _source(db, **{missing: "   "})


def test_registration_is_idempotent_but_a_new_version_is_a_new_source(db):
    first = _source(db, version="2020")
    again = _source(db, version="2020")
    assert again.id == first.id, "re-registering the same document must not duplicate it"

    newer = _source(db, version="2024")
    assert newer.id != first.id, "a new revision is a distinct source, not a dedupe"


def test_a_new_source_is_not_verified_until_someone_verifies_it(db):
    src = _source(db)
    assert src.verification_status == service.VERIFICATION_PENDING
    assert src.verified_at is None

    _verify(db, src)
    assert src.verification_status == service.VERIFICATION_VERIFIED
    assert src.verified_by_user_id == 1
    assert src.verified_at is not None


# --------------------------------------------------------------------------
# Links: traceability, and disagreement preserved as disagreement
# --------------------------------------------------------------------------


def test_a_link_without_context_is_refused(db):
    """A link that does not say what it supports is a citation, not traceability."""
    src = _source(db)
    with pytest.raises(service.EvidenceRegistryError):
        service.link_content(
            db,
            content_type="plan_exercise",
            content_id=1,
            source=src,
            evidence_context="   ",
        )


def test_conflicting_authorities_are_preserved_as_conflict(db):
    """v7 forbids averaging disagreement into a false consensus."""
    a = _source(db, org="Fictional Society A", version="2023")
    b = _source(db, org="Fictional Society B", version="2023")
    assert a.id != b.id, "two societies are two sources"

    service.link_content(
        db,
        content_type="plan_exercise",
        content_id=3,
        source=a,
        evidence_context="supports starting at 20 minutes",
        agreement_status=service.AGREEMENT_CONFLICTING,
        comparison_note="Society A starts at 20 minutes; Society B starts at 10.",
    )
    service.link_content(
        db,
        content_type="plan_exercise",
        content_id=3,
        source=b,
        evidence_context="supports starting at 10 minutes",
        agreement_status=service.AGREEMENT_CONFLICTING,
        comparison_note="Society B starts at 10 minutes; Society A starts at 20.",
    )

    evidence = service.evidence_for_content(db, content_type="plan_exercise", content_id=3)
    assert len(evidence) == 2, "both positions survive; neither is dropped as the loser"
    assert all(e["agreement_status"] == service.AGREEMENT_CONFLICTING for e in evidence)
    assert all(e["comparison_note"] for e in evidence)


def test_a_conflict_with_no_explanation_is_refused(db):
    """Marking a link conflicting without saying how loses the conflict itself."""
    src = _source(db)
    with pytest.raises(service.EvidenceRegistryError):
        service.link_content(
            db,
            content_type="plan_exercise",
            content_id=4,
            source=src,
            evidence_context="supports the duration",
            agreement_status=service.AGREEMENT_CONFLICTING,
        )


# --------------------------------------------------------------------------
# Coverage and freshness: report the gap, never fill it
# --------------------------------------------------------------------------


def test_unverified_sources_do_not_make_a_specialty_look_covered(db):
    """The floor counts VERIFIED sources.

    Otherwise a curator could paste six unchecked links and the specialty would
    report itself well-evidenced.
    """
    for i in range(service.SPECIALTY_SOURCE_FLOOR):
        _source(db, specialty="neurology", version=f"v{i}")

    row = next(r for r in service.specialty_coverage(db) if r["specialty"] == "neurology")
    assert row["total_sources"] == service.SPECIALTY_SOURCE_FLOOR
    assert row["verified_sources"] == 0
    assert row["meets_floor"] is False
    assert row["shortfall"] == service.SPECIALTY_SOURCE_FLOOR


def test_coverage_reports_the_shortfall_honestly(db):
    for i in range(service.SPECIALTY_SOURCE_FLOOR):
        _verify(db, _source(db, specialty="neurology", version=f"v{i}"))
    _verify(db, _source(db, specialty="cardiology", version="2024"))

    coverage = {r["specialty"]: r for r in service.specialty_coverage(db)}
    assert coverage["neurology"]["meets_floor"] is True
    assert coverage["neurology"]["shortfall"] == 0
    assert coverage["cardiology"]["meets_floor"] is False
    assert coverage["cardiology"]["shortfall"] == service.SPECIALTY_SOURCE_FLOOR - 1


def test_superseded_sources_do_not_count_toward_coverage(db):
    """Otherwise retiring a document would leave the specialty looking unchanged."""
    kept = _verify(db, _source(db, specialty="cardiology", version="2024"))
    retired = _verify(db, _source(db, specialty="cardiology", version="2015"))
    replacement = _verify(db, _source(db, specialty="cardiology", version="2025"))
    service.supersede(db, old_source=retired, new_source=replacement)

    row = next(r for r in service.specialty_coverage(db) if r["specialty"] == "cardiology")
    assert row["verified_sources"] == 2
    assert {kept.id, replacement.id}

    profile_ids = {s["id"] for s in service.specialty_profile(db, specialty="cardiology")}
    assert retired.id not in profile_ids


def test_a_never_checked_source_is_reported_as_unknown_freshness(db):
    src = _source(db)
    stale = service.stale_sources(db)
    assert [s["id"] for s in stale] == [src.id]
    assert stale[0]["never_checked"] is True


def test_a_recently_checked_source_is_not_stale(db):
    src = _source(db)
    _verify(db, src)  # verification records last_checked_at
    assert service.stale_sources(db) == []

    # Push the check back beyond the window.
    src.last_checked_at = datetime.now(timezone.utc) - timedelta(
        days=service.DEFAULT_STALE_DAYS + 1
    )
    db.flush()
    assert [s["id"] for s in service.stale_sources(db)] == [src.id]
    assert service.stale_sources(db)[0]["never_checked"] is False


def test_coverage_never_invents_a_source_to_close_a_gap(db):
    """The registry reports what is missing. It must not manufacture authority.

    This is the property that keeps the whole module honest: a shortfall stays a
    shortfall until a human curates it.
    """
    _source(db, specialty="cardiology")
    before = db.query(SpecialtyEvidenceSource).count()

    service.specialty_coverage(db)
    service.stale_sources(db)
    service.specialty_profile(db, specialty="cardiology")

    assert db.query(SpecialtyEvidenceSource).count() == before


# --------------------------------------------------------------------------
# Rejection and retraction: a stronger signal than supersession
# --------------------------------------------------------------------------


def test_a_rejected_source_is_not_offered_as_backing_the_specialty(db):
    """Rejecting a source and still listing it would undo the rejection.

    v7 section 28 requires detecting retractions, not only supersessions. A
    source withdrawn by its publisher, or checked and found not to be what it
    claimed, must stop appearing as current.
    """
    good = _verify(db, _source(db, version="2024"))
    bad = _source(db, version="2019", org="Fictional Retracted Body")
    service.verify_source(db, source=bad, actor_id=1, verified=False)

    current = service.specialty_profile(db, specialty="cardiology")
    assert [s["id"] for s in current] == [good.id]

    # Still inspectable on request: a plan written against it needs its basis
    # to remain visible, marked for what it is.
    everything = service.specialty_profile(db, specialty="cardiology", include_withdrawn=True)
    assert {s["id"] for s in everything} == {good.id, bad.id}


def test_content_on_a_rejected_source_enters_the_review_queue(db):
    """Content resting on a retracted source is MORE urgent than superseded.

    Superseded content followed advice that was sound at the time. Rejected
    content may never have been sound, so it cannot be the one case that slips
    past the queue.
    """
    bad = _source(db)
    service.link_content(
        db,
        content_type="plan_exercise",
        content_id=42,
        source=bad,
        evidence_context="supports the resistance progression",
    )
    assert service.content_needing_review(db) == []

    service.verify_source(db, source=bad, actor_id=1, verified=False)

    queue = service.content_needing_review(db)
    assert [(q["content_type"], q["content_id"]) for q in queue] == [("plan_exercise", 42)]
    assert queue[0]["reason"] == "rejected"

    evidence = service.evidence_for_content(db, content_type="plan_exercise", content_id=42)
    assert evidence[0]["needs_review"] is True
    assert evidence[0]["withdrawn_reason"] == "rejected"


def test_rejection_is_reported_ahead_of_supersession(db):
    """If a source was replaced and then found wrong, wrongness is the headline."""
    old = _source(db, version="2020")
    new = _source(db, version="2024")
    service.supersede(db, old_source=old, new_source=new)
    service.verify_source(db, source=old, actor_id=1, verified=False)

    assert service.withdrawn_reason(old) == "rejected"


def test_a_pending_source_is_not_treated_as_withdrawn(db):
    """Unchecked is not the same as discredited.

    A pending source still appears, labelled pending, because hiding it would
    silently drop evidence nobody has gotten to yet -- while counting it toward
    the floor would overstate coverage. It does neither.
    """
    src = _source(db)
    assert service.is_withdrawn(src) is False
    assert service.withdrawn_reason(src) is None

    profile = service.specialty_profile(db, specialty="cardiology")
    assert [p["verification_status"] for p in profile] == [service.VERIFICATION_PENDING]

    row = next(r for r in service.specialty_coverage(db) if r["specialty"] == "cardiology")
    assert row["verified_sources"] == 0
