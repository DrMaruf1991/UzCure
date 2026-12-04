"""
Exercise Library — DB-backed exercise registry replacing hardcoded registries.
Exercises across 14 specialties. Actual count from DB (seeded from registry .py files).
New exercises can be added via admin API without code changes.
"""

from sqlalchemy import BigInteger, CheckConstraint, Column, ForeignKey, Integer, String, Boolean, Text, DateTime, JSON, ARRAY, Numeric, text
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.sql import func
from app.db.database import Base


# THE CATALOGUE MUST BE ABLE TO SAY "NO DEMONSTRATION IS WANTED HERE".
#
# `video_status` tracked the ASSET PIPELINE correctly — verified / placeholder /
# unavailable — but had no term for an exercise that needs no movement
# demonstration at all. Breathing education, activity pacing, energy
# conservation and ADL advice were therefore stored as `unavailable`, which
# reads as MISSING. Three separate audits reported the resulting non-defect, one
# of them inverted ("only 5 of 95 educational exercises have video —
# particularly low"), which is exactly what the design predicts because
# education has nothing to demonstrate. The measurements were never wrong; the
# vocabulary was.
#
# Production distribution when this was added (2026-08-31):
#   verified 1014 · placeholder 958 · unavailable 489 · no CHECK constraint
#
# `NOT_REQUIRED` is backward-compatible by construction: every consumer gates on
# `video_status == "verified"`, so a not-required exercise serves no video today
# exactly as an unavailable one does. What changes is that coverage reporting
# and the doctor's "add a video" affordance can now tell a deliberate absence
# from a gap.
VIDEO_STATUS_VERIFIED = "verified"
VIDEO_STATUS_PLACEHOLDER = "placeholder"
VIDEO_STATUS_UNAVAILABLE = "unavailable"
VIDEO_STATUS_NOT_REQUIRED = "not_required"
VIDEO_STATUS_PENDING_REVIEW = "pending_review"

VIDEO_STATUS_VOCABULARY = frozenset(
    {
        VIDEO_STATUS_VERIFIED,
        VIDEO_STATUS_PLACEHOLDER,
        VIDEO_STATUS_UNAVAILABLE,
        VIDEO_STATUS_NOT_REQUIRED,
        VIDEO_STATUS_PENDING_REVIEW,
    }
)


def video_is_a_gap(video_status: str | None) -> bool:
    """True only when a demonstration is wanted and absent.

    A deliberate `not_required` is NOT a gap, and must never be counted as one
    in coverage reporting or shown to a doctor as media to supply.
    """
    return str(video_status or "").strip() in {
        VIDEO_STATUS_PLACEHOLDER,
        VIDEO_STATUS_UNAVAILABLE,
        VIDEO_STATUS_PENDING_REVIEW,
    }


def _playable_video_url(video_url: str | None, video_status: str | None) -> str | None:
    """Return the URL a client can actually play, or None.

    Two rules, in order:

    1. PIPE-06 gate — only a "verified" asset is surfaced. A placeholder URL
       (asset not uploaded/confirmed) is withheld so nothing renders a dead link.

    2. SAS suffix — when VIDEO_URL_QUERY is set, append it. This exists so a
       PRIVATE blob container can be served by short-lived SAS without writing
       the token into the database: rotating an expiring SAS becomes a one-line
       app-setting change instead of rewriting every row. Storing the token in
       video_url would also leak it into audit rows and version history.

    Read at call time rather than import time so a rotated token takes effect on
    the next request without a restart.
    """
    if not video_url or video_status != "verified":
        return None

    from app.core.config import get_settings

    query = (getattr(get_settings(), "VIDEO_URL_QUERY", "") or "").lstrip("?")
    if not query:
        return video_url

    # THE TOKEN GOES ONLY TO OUR OWN HOST.
    #
    # This appended unconditionally. `POST/PUT /admin/registry/exercises`
    # accepts `video_url` with no host validation, so a registry row can hold a
    # third-party URL (YouTube, a clinic's own CDN) -- and every read path would
    # hand that host our storage SAS. Proven by probe.
    #
    # `VIDEO_BASE_URL` is the only thing that can say what is ours. Unset means
    # nothing is ours, so nothing is signed: a video without its SAS is a broken
    # video, our credential given to someone else is a leak, and the second is
    # far worse.
    from urllib.parse import urlsplit

    try:
        base = (getattr(get_settings(), "VIDEO_BASE_URL", "") or "").strip()
        parsed = urlsplit(video_url)
        ours = urlsplit(base).netloc.lower() if base else ""
        theirs = parsed.netloc.lower()
    except Exception:  # noqa: BLE001
        return video_url
    # https only: an http or scheme-relative URL matched on host alone and got
    # the storage token, which is then readable by anyone on the path.
    if parsed.scheme != "https":
        return video_url
    if not ours or ours != theirs:
        return video_url
    # A stored URL should never carry its own query, but don't build a broken
    # one if it somehow does.
    separator = "&" if "?" in video_url else "?"
    return f"{video_url}{separator}{query}"


#: The only `approval_status` a generation may offer to the author or the doctor.
REGISTRY_ROW_APPROVED = "approved"
#: The status of a row nobody has approved yet (also the insert default).
REGISTRY_ROW_PENDING_REVIEW = "pending_review"


class ExerciseLibrary(Base):
    __tablename__ = "exercise_library"
    __table_args__ = (
        CheckConstraint("amount_requirement IS NULL OR amount_requirement IN ('required', 'not_required')", name="ck_exercise_library_amount_requirement"),
        CheckConstraint("governance_tier IN ('AUTO_APPROVED', 'REVIEW_REQUIRED')", name="ck_exercise_library_governance_tier"),
        # PostgreSQL JSON ownership guard; SQLite is not the deployed registry authority.
        CheckConstraint("amount_requirement IS NULL OR amount_requirement <> 'not_required' OR ((default_sets IS NULL OR default_sets = '') AND (default_reps IS NULL OR default_reps = '') AND (default_hold IS NULL OR default_hold = '') AND (dosage_ranges IS NULL OR dosage_ranges::jsonb = 'null'::jsonb OR (jsonb_typeof(dosage_ranges::jsonb) = 'object' AND (jsonb_strip_nulls(dosage_ranges::jsonb) - ARRAY['days','days_max','days_min','days_per_week','days_per_week_max','days_per_week_min','frequency','rest','rest_max','rest_min','rest_minutes','rest_minutes_max','rest_minutes_min','rest_seconds','rest_seconds_max','rest_seconds_min','sessions_per_day','sessions_per_day_max','sessions_per_day_min','sessions_per_week','sessions_per_week_max','sessions_per_week_min']::text[]) = '{}'::jsonb)))", name="ck_exercise_library_amount_consistency").ddl_if(dialect="postgresql"),
    )

    amount_requirement = Column(String(20), nullable=True)

    id = Column(Integer, primary_key=True, index=True)

    # Identity
    # The unique constraint's index (exercise_library_exercise_id_key) serves every
    # lookup; a second, non-unique index on the same column was redundant (v1212).
    exercise_id = Column(String(100), unique=True, nullable=False)
    canonical_name = Column(String(300), nullable=False)
    display_name = Column(JSON, nullable=True)  # {"en": "...", "ru": "...", "uz": "..."}
    instructions = Column(JSON, nullable=True)  # Canonical language -> source instruction text.
    aliases = Column(JSON, nullable=True)  # ["Supine reaching", "Forward reach"]

    # Classification
    specialty = Column(String(50), nullable=False, index=True)  # neuro, ortho, cardiac
    body_system = Column(String(50), nullable=True)  # NEURO_BRAIN, NEURO_SPINE, etc.
    body_region = Column(String(50), nullable=True, index=True)  # UL, LL, TRUNK, etc.
    category = Column(String(100), nullable=True)  # strength, mobility, balance, etc.
    subcategory = Column(String(100), nullable=True)

    # Clinical
    allowed_phases = Column(JSON, nullable=True)  # ["acute", "subacute", "chronic"]
    applicable_conditions = Column(JSON, nullable=True)  # ["stroke", "parkinson"]
    contraindications = Column(JSON, nullable=True)  # ["unstable_fracture"]
    precautions = Column(JSON, nullable=True)  # ["monitor_bp"]
    evidence_level = Column(String(10), nullable=True)  # A, B, C
    evidence_source = Column(String(500), nullable=True)
    safety_level = Column(String(20), nullable=True)  # very_low, low, moderate, high

    # Dosing
    default_sets = Column(String(50), nullable=True)  # "2-3"
    default_reps = Column(String(50), nullable=True)  # "10-15"
    default_hold = Column(String(50), nullable=True)  # "5-10 seconds"
    default_frequency = Column(String(100), nullable=True)
    progression_criteria = Column(Text, nullable=True)

    # Video
    video_url = Column(String(500), nullable=True)
    thumbnail_url = Column(String(500), nullable=True)
    # PIPE-06 FIX: video_status tracks whether video actually exists.
    # Values: verified (confirmed accessible), placeholder (URL generated but not uploaded),
    # pending (upload in progress), unavailable (checked and missing).
    # Before this fix: placeholder URLs passed validation as if videos existed.
    video_status = Column(String(20), nullable=True, default="placeholder")
    video_content_sha256 = Column(String(64), nullable=True)
    video_content_review = Column(JSON, nullable=True)
    # Transport is separate from the original URL/hash/text a clinician
    # reviewed. This reference alone supplies neither source nor review rights.
    video_managed_object_id = Column(String(36), ForeignKey("managed_media_objects.id"), nullable=True)

    # Equipment & environment
    equipment_needed = Column(JSON, nullable=True)
    supervision_level = Column(String(50), nullable=True)

    # Metadata
    source_registry = Column(String(50), nullable=True)  # canonical, extended, ortho, cardiac
    quality_score = Column(Numeric(5, 2), default=100.0)  # 0-100, for cache-discovered exercises
    times_used = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # v6.1 enhancements
    dosage_ranges = Column(
        JSON, nullable=True
    )  # {"sets_min":1,"sets_max":4,"reps_min":5,"reps_max":20}
    equipment_materials = Column(ARRAY(String), nullable=True)
    exercise_tags = Column(ARRAY(String), nullable=True)

    # WORLD-CLASS: Version tracking + structured evidence
    version = Column(Integer, default=1, nullable=True)  # Increments on each update
    updated_by = Column(String(100), nullable=True)  # Who made the change
    change_reason = Column(String(500), nullable=True)  # Why it was changed
    evidence_pmids = Column(JSON, nullable=True)  # ["12345678", "87654321"] — PubMed IDs
    icf_codes = Column(JSON, nullable=True)  # ["b710", "d450"] — ICF classification
    # A row is approved only when someone approved it (UA-7, OM-67). The
    # default used to be "approved" here and in v832's server default, so an
    # insert that named no status was stored as reviewed. v1157 moves the
    # server default; `offerable()` is the one predicate a generation reads.
    approval_status = Column(
        String(20),
        default=REGISTRY_ROW_PENDING_REVIEW,
        server_default=REGISTRY_ROW_PENDING_REVIEW,
        nullable=True,
    )  # draft, pending_review, approved

    # WORLD-CLASS: Progression chain — Exercise A → B → C
    # Registry rows are retired (is_active=false), never deleted while referenced:
    # a progression reference is checked at commit and refuses the delete (v1212).
    next_exercise_id = Column(
        String(100),
        ForeignKey(
            "exercise_library.exercise_id", name="fk_registry_next_exercise",
            deferrable=True, initially="DEFERRED",
        ),
        nullable=True,
    )  # Progress to this exercise when criteria met
    prerequisite_exercise_id = Column(
        String(100),
        ForeignKey(
            "exercise_library.exercise_id", name="fk_registry_prerequisite_exercise",
            deferrable=True, initially="DEFERRED",
        ),
        nullable=True,
    )  # Must complete this first
    difficulty_rank = Column(Integer, nullable=True)  # 1=easiest → 10=hardest within same category

    # v1259 clinical exercise knowledge columns (PostgreSQL JSONB/TSVECTOR with SQLite-safe variants).
    # IMPORTANT: `governance_tier == 'AUTO_APPROVED'` is NEVER clinical dose-review approval and
    # never substitutes for `approval_status == 'approved'` or a committed Source3 dose receipt.
    clinical_profile = Column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    evidence_provenance = Column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    governance_tier = Column(
        String(32),
        nullable=False,
        default="AUTO_APPROVED",
        server_default="AUTO_APPROVED",
    )
    search_tsv = Column(Text().with_variant(TSVECTOR, "postgresql"), nullable=True)

    @classmethod
    def offerable(cls):
        """SQL criteria for a row a generation may offer: active AND approved.

        One predicate for every engine registry read (pool, vocabulary,
        single-row lookup), the same rule the doctor's edit lookup applies. A
        row imported for review, rejected, or with no recorded status (NULL)
        is not offered: absence of an approval is not an approval.
        """
        return (cls.is_active.is_(True), cls.approval_status == REGISTRY_ROW_APPROVED)

    def has_reviewed_video(self) -> bool:
        """The ONE answer to "does this exercise have a video" for every surface.

        A stored address alone is not a video: it must be transport-verified and
        carry a recorded content review naming this file, address and exercise
        text (registry_media_review). The review compares a fingerprint SQL
        cannot compute, so browse filters and header counts ask this method
        instead of re-implementing `video_status == "verified"`, which counted
        and listed rows whose own payload says has_video=false (C1-ASSETS-01,
        preview 4aa8f0c0, 2026-10-28: 3 of 959 listed rows).
        """
        from app.core.registry_media_authority import registry_media_review

        return bool(self.video_url) and registry_media_review(self) is not None

    def to_dict(self):
        reviewed_video = self.has_reviewed_video()
        return {
            "exercise_id": self.exercise_id,
            "canonical_name": self.canonical_name,
            "display_name": self.display_name,
            "aliases": self.aliases,
            "instructions": self.instructions,
            "specialty": self.specialty,
            "body_system": self.body_system,
            "body_region": self.body_region,
            "category": self.category,
            "allowed_phases": self.allowed_phases,
            "applicable_conditions": self.applicable_conditions,
            "contraindications": self.contraindications,
            "precautions": self.precautions,
            "supervision_level": self.supervision_level,
            "progression_criteria": self.progression_criteria,
            "evidence_level": self.evidence_level,
            "evidence_source": self.evidence_source,
            "safety_level": self.safety_level,
            "default_sets": self.default_sets,
            "default_reps": self.default_reps,
            "default_hold": self.default_hold,
            "default_frequency": self.default_frequency,
            "amount_requirement": self.amount_requirement,
            # Single source of truth: a video is only surfaced as playable when its
            # asset is confirmed (video_status=="verified") and reviewed. It is
            # surfaced as the API's AUTHENTICATED review playback path, never the
            # stored source address: that address is the public
            # /media/exercise-videos/ alias, which staging served to anonymous
            # requests (root V-SEC, probe 206 video/mp4 without a login). The
            # source address stays server-side as the registration source.
            "video_url": (
                f"/api/registry/video-reviews/{self.exercise_id}/content"
                if reviewed_video and _playable_video_url(self.video_url, self.video_status) else None
            ),
            "video_status": self.video_status,
            "has_video": reviewed_video,
            "source_registry": self.source_registry,
            "quality_score": self.quality_score,
            "times_used": self.times_used,
            "is_active": self.is_active,
            "dosage_ranges": self.dosage_ranges,
            "equipment_materials": self.equipment_materials,
            "equipment_needed": self.equipment_needed,
            "exercise_tags": self.exercise_tags,
            "version": self.version,
            "updated_by": self.updated_by,
            "evidence_pmids": self.evidence_pmids,
            "icf_codes": self.icf_codes,
            "approval_status": self.approval_status,
            "next_exercise_id": self.next_exercise_id,
            "prerequisite_exercise_id": self.prerequisite_exercise_id,
            "difficulty_rank": self.difficulty_rank,
            "clinical_profile": self.clinical_profile if self.clinical_profile is not None else {},
            "evidence_provenance": self.evidence_provenance if self.evidence_provenance is not None else {},
            "governance_tier": self.governance_tier,
        }


class ExerciseRegistryDoseReceipt(Base):
    """Backend-owned projection of current committed Source3 dose review receipts (v1260).

    Maintained in the same transaction after authority audit writes and reconciled
    idempotently at boot from `current_dose_reviews()`. Read-only engine consumers
    join on `(exercise_id, row_id, registry_version)` and validate `dose_sha256`.
    """

    __tablename__ = "exercise_registry_dose_receipts"
    __table_args__ = (
        CheckConstraint("row_id > 0", name="ck_exercise_registry_dose_receipts_row_id"),
        CheckConstraint("registry_version > 0", name="ck_exercise_registry_dose_receipts_version"),
        CheckConstraint("audit_id > 0", name="ck_exercise_registry_dose_receipts_audit_id"),
        CheckConstraint("source_contract = 'registry-metadata-source/3'", name="ck_exercise_registry_dose_receipts_contract"),
    )

    exercise_id = Column(
        String(100),
        ForeignKey("exercise_library.exercise_id", ondelete="CASCADE"),
        primary_key=True,
    )
    row_id = Column(Integer, nullable=False)
    registry_version = Column(Integer, nullable=False)
    audit_id = Column(BigInteger, nullable=False, index=True)
    review_id = Column(String(128), nullable=False)
    source_contract = Column(String(64), nullable=False)
    dose_sha256 = Column(String(64), nullable=False)
    dose_review = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)
    projected_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

# Registry identity write guard (RC-031)
# Owner decision 2026-10-08. Every registry writer in the assembled backend
# (admin create/update, CSV import, canonical provisioning and sync, video
# review, seeders) writes through this ORM model, so the guard lives with the
# model: after each flush, the offerable rows of every name group the flush
# touched are read back in the same transaction, and a conflict the reviewed
# source does not already carry (app.core.registry_identity) fails the flush,
# which rolls the write back. A raw-SQL writer of identity columns is refused
# by tests/unit/test_registry_writes_are_orm_guarded.py.

from sqlalchemy import event as _event  # noqa: E402
from sqlalchemy.orm import Session as _Session  # noqa: E402


def _serialize_registry_identity_writes(session, _flush_context, _instances) -> None:
    """Serialize registry writes before DML so after_flush sees committed peers.

    The transaction lock lasts through commit/rollback. READ COMMITTED makes
    the conflict SELECT observe the prior writer after its lock is released.
    """
    from sqlalchemy import inspect

    identity_fields = ("exercise_id", "canonical_name", "specialty", "safety_level", "is_active", "approval_status")
    inserted_or_deleted = any(isinstance(obj, ExerciseLibrary) for obj in (*session.new, *session.deleted))
    identity_updated = any(
        isinstance(obj, ExerciseLibrary) and any(inspect(obj).attrs[name].history.has_changes() for name in identity_fields)
        for obj in session.dirty
    )
    if not inserted_or_deleted and not identity_updated:
        return
    connection = session.connection(bind_arguments={"mapper": ExerciseLibrary})
    if connection.dialect.name != "postgresql":
        return
    from sqlalchemy import text

    if connection.get_isolation_level() != "READ COMMITTED":
        raise ValueError("Registry identity writes require READ COMMITTED isolation")
    connection.execute(text("SELECT pg_advisory_xact_lock(1380271954, 31)"))


def _refuse_registry_identity_conflicts(session, _flush_context) -> None:
    from app.core.registry_identity import (
        IdentityRow,
        RegistryIdentityConflictError,
        identity_report,
        name_key,
        refused_groups,
    )

    touched = {
        (name_key(obj.canonical_name), obj.specialty)
        for obj in (*session.new, *session.dirty)
        if isinstance(obj, ExerciseLibrary) and obj.is_active is True and obj.approval_status == REGISTRY_ROW_APPROVED
    }
    touched.discard(("", None))
    if not touched:
        return
    from sqlalchemy import select

    found = session.execute(
        select(
            ExerciseLibrary.exercise_id,
            ExerciseLibrary.canonical_name,
            ExerciseLibrary.specialty,
            ExerciseLibrary.safety_level,
        ).where(*ExerciseLibrary.offerable(), ExerciseLibrary.specialty.in_({s for _, s in touched if s is not None}))
    ).all()
    report = identity_report(IdentityRow(str(i), n or "", s, l) for i, n, s, l in found)
    refused = refused_groups(report, touched)
    if refused:
        raise RegistryIdentityConflictError(refused)


_event.listen(_Session, "before_flush", _serialize_registry_identity_writes)
_event.listen(_Session, "after_flush", _refuse_registry_identity_conflicts)
