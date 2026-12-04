from sqlalchemy import (
    JSON,
    CheckConstraint,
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
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.sql import func

from app.core.encryption import EncryptedJSON, EncryptedString
from app.db.database import Base
from app.core import runtime_identity as _runtime_identity

# THE ACTIVE STATUSES: a job that still holds its request and its patient.
# Approval owns the same patient episode until its transaction completes, so
# `approving` is active like `queued` and `running`. Admission
# (request_receipts, generation_episode) and the two partial UNIQUE indexes
# below read this one tuple. The indexes used to cover queued|running only, so
# the database guard stopped protecting the moment a job entered `approving`
# while admission still treated it as holding the patient (HX D c2/d1; v1170).
ACTIVE_JOB_STATUSES: tuple[str, ...] = ("queued", "running", "approving")
# EVERY STATUS A JOB ROW MAY HOLD (DB-4). Five modules write the status
# (job_repo, recovery, worker, approval, migrations); the database refuses any
# other value (ck_plan_generation_jobs_status, v1173), so a typo or a retired
# state cannot land and silently fall out of every status filter. The API's
# JobStatusFilter lists the same nine.
JOB_STATUSES: tuple[str, ...] = (
    "queued", "running", "succeeded", "failed", "cancelled",
    "needs_clinician_input", "approving", "approved", "rejected",
)
_JOB_STATUS_CHECK = "status IN (" + ", ".join(f"'{s}'" for s in JOB_STATUSES) + ")"
# application/generation_outcome.TERMINAL_OUTCOMES (kept literal: models import no application code).
JOB_OUTCOMES = ("completed_four_language", "draft_incomplete", "stopped_technical")
_OUTCOME_CHECK = "outcome IS NULL OR outcome IN (" + ", ".join(f"'{o}'" for o in JOB_OUTCOMES) + ")"
_ACTIVE_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in ACTIVE_JOB_STATUSES) + ")"

# Idempotency: at most ONE active job per identical request per doctor+clinic.
# A partial UNIQUE index (not a plain unique constraint, which can't be
# conditional) makes a concurrent duplicate submit collide at the DB layer
# instead of billing a second full generation. Ended jobs
# (succeeded|failed|cancelled|needs_clinician_input|approved|rejected) are OUT
# of the predicate so a doctor can still re-generate the same input.
_INFLIGHT_PREDICATE = _ACTIVE_STATUS_SQL
# C6: at most one active generation per patient and clinic, whoever submitted
# it (v1130, v1170). Rows without a patient never collide.
_PATIENT_SINGLE_FLIGHT_PREDICATE = _ACTIVE_STATUS_SQL + " AND patient_id IS NOT NULL"


class PlanGenerationJob(Base):
    __tablename__ = "plan_generation_jobs"

    __table_args__ = (
        Index("ix_plan_jobs_status_deadline", "status", "generation_deadline_at"),
        CheckConstraint(_JOB_STATUS_CHECK, name="ck_plan_generation_jobs_status"),
        # The typed terminal outcome (v1218): one of three words.
        CheckConstraint(_OUTCOME_CHECK, name="ck_plan_generation_jobs_outcome"),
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
            text("created_at DESC"),
            text("id DESC"),
        ),
        # The completion-notice reconcile reads succeeded jobs of one window,
        # oldest first (v1211), not every succeeded job ever recorded.
        Index(
            "ix_plan_jobs_succeeded_completed",
            "completed_at",
            "id",
            postgresql_where=text("status = 'succeeded'"),
            sqlite_where=text("status = 'succeeded'"),
        ),
    )

    id = Column(String(36), primary_key=True)  # UUID4 hex string
    # THE FOREIGN KEYS THE DATABASE ENFORCES, declared (DD-5). They lived only
    # in migrations (v943, v955, v1150), so the ORM-built test schema had none
    # and no test could see an FK violation. `doctor_id` is NOT NULL and its key
    # was ON DELETE SET NULL, so deleting any doctor with jobs raised a NOT NULL
    # violation; a generation record keeps its author, so the key RESTRICTs
    # (v1173): the account is deactivated, never deleted from under its records.
    # No separate doctor_id index: the two (doctor_id, clinic_id, ...) indexes
    # above lead with it (DB-5).
    doctor_id = Column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    clinic_id = Column(
        Integer, ForeignKey("clinics.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # patients.id ON DELETE CASCADE (v1150; v943 had SET NULL, which kept a
    # deleted patient's encrypted job rows ownerless); the job's calls, events,
    # media and receipts cascade from the job.
    patient_id = Column(
        Integer, ForeignKey("patients.id", ondelete="CASCADE"), nullable=True, index=True
    )
    document_id = Column(
        Integer,
        ForeignKey("clinical_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    request_payload = Column(EncryptedJSON, nullable=False)
    request_hash = Column(String(64), nullable=False, index=True)
    # OWNER EXPERIMENT (2026-10-16): the generation strategy this job runs under
    # (application/generation_strategy.py). NULL on rows written before v1225 and
    # read as the production contract (three_stage); never defaulted on write.
    generation_strategy = Column(String(32), nullable=True)
    # Immutable submission clock, queryable without decrypting the request.
    generation_deadline_at = Column(DateTime(timezone=True), nullable=True)
    # D8: the build that wrote this row (app.core.runtime_identity, the one
    # source). NULL means the runtime was not given that identity.
    engine_commit = Column(String(40), nullable=True, default=lambda: _runtime_identity.engine_commit())
    image_id = Column(String(71), nullable=True, default=lambda: _runtime_identity.image_id())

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
    # bodies normally remain in the existing call ledger; the checkpoint stores
    # their references plus evidence/registry snapshots and dispatch state.
    #
    # PER-ENTRY ROWS (DB-2). The column holds the identity header; each entry is
    # a row of plan_generation_checkpoint_entries, encrypted on its own. The
    # running pipeline reads and writes single entries
    # (candidate_checkpoint.SqlCandidateCheckpoint); `candidate_checkpoint_json`
    # below is the whole document for the rare whole-document readers and
    # writers (retry reset, adoption, recovery): header + entries on read,
    # header + one row per entry on write. A document stored before v1155 keeps
    # its entries in the column and is read the same way.
    _checkpoint_header = Column("candidate_checkpoint_json", EncryptedJSON, nullable=True)

    @hybrid_property
    def candidate_checkpoint_json(self):
        # A poll's read-only view (states, uncertain records), when one is set.
        if "_checkpoint_view" in self.__dict__:
            return self.__dict__["_checkpoint_view"]
        from app.features.plan_generation.infrastructure.checkpoint_entries import load_document

        return load_document(self)

    @candidate_checkpoint_json.inplace.setter
    def _candidate_checkpoint_json_setter(self, document) -> None:
        from app.features.plan_generation.infrastructure.checkpoint_entries import store_document

        self.__dict__.pop("_checkpoint_view", None)
        store_document(self, document)

    @candidate_checkpoint_json.inplace.expression
    @classmethod
    def _candidate_checkpoint_json_expression(cls):
        return cls._checkpoint_header

    verdict = Column(String(40), nullable=True)
    # WHAT THE RUN REACHED (v1218, ROOT-LEDGER S2): completed_four_language |
    # draft_incomplete | stopped_technical, written by the success write in its
    # fenced UPDATE (application/generation_outcome.terminal_outcome). A saved
    # draft keeps status `succeeded`; every reader that must know whether a plan
    # exists reads this column, never the status and never the result.
    outcome = Column(String(32), nullable=True)
    # A plain copy of the result's escalation level (v1181, HX L-36), stamped
    # by every result writer, so the job queue reads no encrypted result.
    escalation_level = Column(String(16), nullable=True)
    # The registry exercise ids whose videos the result binds (v1181, HX F-08),
    # so an unchanged poll of a finished plan reads its media authority without
    # decrypting the plan. Registry keys only; NULL on rows stored before v1181.
    media_registry_ids = Column(JSON, nullable=True)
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

    plan_id = Column(
        Integer, ForeignKey("rehab_plans.id", ondelete="SET NULL"), nullable=True, index=True
    )
    approved_at = Column(DateTime(timezone=True), nullable=True)
    approved_by_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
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
    # exercise. Declared with the database's own foreign key
    # (ai_suggested_exercises_promoted_fkey, ON DELETE SET NULL): the ORM test
    # schema must refuse what production refuses (E4-2, FK drift gate).
    promoted_to_exercise_id = Column(
        String(100),
        ForeignKey(
            "exercise_library.exercise_id",
            name="ai_suggested_exercises_promoted_fkey",
            ondelete="SET NULL",
        ),
        nullable=True,
    )


# The checkpoint entry table travels with this one in ORM-built schemas (DB-2).
import app.models.plan_generation_checkpoint_entry  # noqa: E402,F401


# A poll's read-only checkpoint view (`_checkpoint_view`, set by SqlJobRepo.get)
# describes the row as that poll loaded it. It is not a mapped attribute, so an
# expire or refresh left it behind: a later reader of the same object in the same
# session got the poll's states instead of the stored document (a test refreshed a
# job after a Retry and read the pre-Retry 'pending' entry; measured on
# PostgreSQL 2026-10-05). It goes whenever the row's loaded state does.
def _drop_checkpoint_view(target, *args, **kwargs) -> None:
    target.__dict__.pop("_checkpoint_view", None)


def _bind_checkpoint_view_lifetime() -> None:
    from sqlalchemy import event

    for name in ("expire", "refresh", "refresh_flush"):
        if not event.contains(PlanGenerationJob, name, _drop_checkpoint_view):
            event.listen(PlanGenerationJob, name, _drop_checkpoint_view)


_bind_checkpoint_view_lifetime()
