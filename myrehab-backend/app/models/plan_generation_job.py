from sqlalchemy import (
    JSON,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.sql import func

from app.core.encryption import EncryptedJSON, EncryptedString
from app.db.database import Base

# Idempotency: at most ONE in-flight (queued|running) job per identical request
# per doctor+clinic. A partial UNIQUE index (not a plain unique constraint, which
# can't be conditional) makes a concurrent duplicate submit collide at the DB
# layer instead of billing a second full Opus generation. Terminal jobs
# (succeeded|failed|cancelled) are deliberately OUT of the predicate so a doctor
# can still re-generate the same input after the first attempt finishes.
_INFLIGHT_PREDICATE = "status IN ('queued', 'running')"
# C6: at most one queued|running generation per patient and clinic, whoever
# submitted it (v1130). Rows without a patient never collide.
_PATIENT_SINGLE_FLIGHT_PREDICATE = "status IN ('queued', 'running') AND patient_id IS NOT NULL"


class PlanGenerationJob(Base):
    __tablename__ = "plan_generation_jobs"

    __table_args__ = (
        Index(
            "uq_plan_job_inflight_hash",
            "doctor_id",
            "clinic_id",
            "request_hash",
            unique=True,
            postgresql_where=text(_INFLIGHT_PREDICATE),
            sqlite_where=text(_INFLIGHT_PREDICATE),
        ),
        Index(
            "uq_plan_job_patient_single_flight",
            "clinic_id",
            "patient_id",
            unique=True,
            postgresql_where=text(_PATIENT_SINGLE_FLIGHT_PREDICATE),
            sqlite_where=text(_PATIENT_SINGLE_FLIGHT_PREDICATE),
        ),
        # Doctor Inbox traversal: scope + typed status filter followed by the
        # exact keyset order. PostgreSQL can scan this btree backwards for both
        # DESC columns, so one index serves the stable newest-first query.
        Index(
            "ix_plan_jobs_doctor_clinic_status_created_id",
            "doctor_id",
            "clinic_id",
            "status",
            "created_at",
            "id",
        ),
    )

    id = Column(String(36), primary_key=True)  # UUID4 hex string
    doctor_id = Column(Integer, nullable=False, index=True)
    clinic_id = Column(Integer, nullable=False, index=True)
    patient_id = Column(Integer, nullable=True, index=True)
    document_id = Column(
        Integer,
        ForeignKey("clinical_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    request_payload = Column(EncryptedJSON, nullable=False)
    request_hash = Column(String(64), nullable=False, index=True)

    # Longest canonical state is ``needs_clinician_input`` (21 chars). Keep
    # headroom for versioned workflow states; the API contract test guards drift.
    status = Column(String(32), nullable=False, default="queued")
    progress_step = Column(String(80), nullable=True)
    result_json = Column(EncryptedJSON, nullable=True)
    error_code = Column(String(80), nullable=True)
    error_message = Column(Text, nullable=True)
    # The TECHNICAL cause chain, for operators. `error_message` is the
    # doctor-facing string and is deliberately generic ("The AI service is
    # temporarily unavailable"); it discards WHY. Every LLM failure is wrapped as
    # `raise LLMUpstreamError(_LLM_UNAVAILABLE_MSG) from e`, so the real cause
    # lived only in a container log line — which on this App Service is not
    # reachable (the log stream serves Kudu traces, not the app container's
    # stdout). A failed generation must state its own cause.
    #
    # Plain structural metadata only: exception types, stable codes and HTTP
    # status. Bounded raw SDK prose belongs exclusively in failure_trace_json.
    error_detail = Column(Text, nullable=True)
    # Encrypted operator-only artifact for failed clinical-claim verification.
    # The public job schema deliberately omits this column. It may contain exact
    # de-identified claim text, evidence passages, ownership and verifier output,
    # which are required to prove a root cause but must never leak through API
    # error responses or plaintext logs.
    failure_trace_json = Column(EncryptedJSON, nullable=True)
    # Durable recovery state scoped to this exact request/policy/owner. Model
    # bodies normally remain in the existing call ledger; this stores their
    # references plus evidence/registry snapshots and dispatch state.
    candidate_checkpoint_json = Column(EncryptedJSON, nullable=True)

    verdict = Column(String(40), nullable=True)
    input_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    cache_read_tokens = Column(Integer, nullable=True)
    estimated_cost_usd = Column(Numeric(10, 4), nullable=True)
    model = Column(String(80), nullable=True)
    # Per-stage LLM attribution: calls/tokens/latency/cost keyed by
    # generation_stage (RC-46). PHI-free -- stage names and numbers only --
    # so it is stored in plaintext JSON and stays aggregatable across jobs,
    # unlike the encrypted clinical columns above.
    stage_usage_json = Column(JSON, nullable=True)
    ai_suggested_exercise_count = Column(Integer, nullable=True)

    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    # Every UPDATE through SQLAlchemy stamps it (onupdate), so it moves whenever
    # the row does: the poll's change marker in its ETag (program C3, v1133).
    updated_at = Column(
        DateTime(timezone=True), nullable=True, server_default=func.now(), onupdate=func.now()
    )
    cancellation_reason = Column(String(200), nullable=True)

    # -- Restart durability: the row states its own liveness ------------------
    # The queue is durable (this row) but execution is not: liveness lives in an
    # asyncio task. Without these three columns "is this job still alive?" can
    # only be ANSWERED BY ASSUMPTION (single instance + startup timing), which is
    # false under App Service's overlapped recycle — the incoming container's
    # sweep runs while the outgoing one is still generating.
    #
    #   worker_id     — which process claimed the job (NULL = unowned/released)
    #   heartbeat_at  — last liveness beat from that process; staleness is
    #                   positive EVIDENCE the owner died, not a guess
    #   attempt_count — bounds resumption so a job that crashes the process
    #                   cannot resurrect itself on every boot
    # v1.1 §5: the technical execution identity, kept beside the business one.
    # The W3C trace context was already propagated into the job payload, but
    # inside an encrypted JSON blob -- carried, yet not addressable. Support's
    # first question is "which generation was this trace", and the reverse.
    trace_id = Column(String(32), nullable=True, index=True)
    worker_id = Column(String(64), nullable=True, index=True)
    heartbeat_at = Column(DateTime(timezone=True), nullable=True, index=True)
    attempt_count = Column(Integer, nullable=False, default=0, server_default=text("0"))

    # -- The clinician's budget, which is NOT attempt_count -------------------
    # `attempt_count` above bounds how many times a crashed PROCESS may resume
    # THIS job. These bound how many times a DOCTOR may ask the same clinical
    # question -- v7 section 20 permits two, after which the next request opens
    # a refreshed episode that reloads patient state rather than replaying what
    # the first attempt loaded.
    #
    #   episode_id     -- which clinical question this attempt belongs to
    #   attempt_index  -- 1-based position within that episode
    #   failure_class  -- transient | validation | clinical | data. A provider
    #                     timeout and a contraindication refusal both leave a
    #                     failed job; treating them alike is how a reproducible
    #                     defect gets spent as retry budget.
    #
    # Nullable because every job written before v1074 predates episodes. NULL
    # means "made before this existed", and nothing backfills it: inventing an
    # episode boundary for historical jobs would fabricate a clinical narrative
    # that never happened.
    episode_id = Column(
        Integer,
        ForeignKey("plan_generation_episodes.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    attempt_index = Column(Integer, nullable=True)
    failure_class = Column(String(20), nullable=True)

    plan_id = Column(Integer, nullable=True, index=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approved_by_id = Column(Integer, nullable=True)
    rejected_at = Column(DateTime(timezone=True), nullable=True)
    rejection_reason = Column(String(500), nullable=True)
    edit_count = Column(Integer, nullable=False, default=0)
    # What the GENERATOR produced, kept once a clinician first edits the plan.
    # Written on the first edit only, so it always holds the model's draft
    # rather than the previous revision: on an artifact that declares
    # ai_generated=true, the question an audit asks is what the model proposed
    # and what the clinician changed. Encrypted, because it is the same
    # clinical content as result_json.
    original_result_json = Column(EncryptedJSON, nullable=True)


class AiSuggestedExercise(Base):
    __tablename__ = "ai_suggested_exercises"

    id = Column(Integer, primary_key=True)
    name = Column(String(300), nullable=False)
    condition = Column(EncryptedString(2048), nullable=True)
    doctor_id = Column(Integer, nullable=False, index=True)
    clinic_id = Column(Integer, nullable=False, index=True)
    plan_job_id = Column(String(36), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="pending_review", index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by = Column(Integer, nullable=True)
    admin_note = Column(Text, nullable=True)
    # Set (raw SQL) when an admin promotes a suggestion into a real library
    # exercise; mirrors the DB FK ai_suggested_exercises.promoted_to_exercise_id
    # -> exercise_library.exercise_id. Declared as a plain column to match this
    # model's convention (doctor_id/clinic_id are plain indexed columns, the DB
    # enforces the foreign keys).
    promoted_to_exercise_id = Column(String(100), nullable=True)
