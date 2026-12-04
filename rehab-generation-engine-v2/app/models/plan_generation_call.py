"""One row per physical model call a generation makes, written BEFORE the call.

WHY A WRITE-AHEAD ROW
---------------------
Production 2026-09-01..02 (audit C-C6): 14 of 41 failed generations died on a
call that never returned - a per-call timeout or a reasoning-ceiling
truncation. Those calls were billed by the provider and recorded nowhere,
because every accounting boundary in the pipeline ran AFTER a response
existed. The failed-spend floor of $37.71 understated reality by at least
$3.5 on the six truncations alone, and the 24-hour cost alert could not see
the spend that rose exactly when generation went wrong.

The row is inserted as `pending` before the request leaves the process and
finalised in `finally`: `completed` with the usage object, `truncated` with
the usage the provider still reports on an incomplete response, `timeout`
or `provider_error` with what is known, `cancelled` when the task was torn
down. Job-level cost is then a SUM over these rows across every attempt,
which is the first cross-check the row's own aggregate has ever had.

WHY THE REQUEST AND RESPONSE ARE STORED
---------------------------------------
Spec §31: never use paid generation as a debugger. Capture one real failure,
freeze its artifacts, replay locally. Until now nothing persisted what a
stage actually sent and received, so every engineering root had to be
rediscovered with another paid run. `request_json` (system blocks, user
message, schema, tool name, routing) and `response_json` (the structured
object the provider returned) are encrypted at rest with the same key as
every other clinical column; `prompt_sha` keys the replay provider without
decrypting anything.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.sql import func

from app.core.encryption import EncryptedJSON
from app.db.database import Base
from app.core import runtime_identity as _runtime_identity


class PlanGenerationCall(Base):
    __tablename__ = "plan_generation_calls"
    __table_args__ = (
        Index("ix_plan_calls_job_attempt_index", "job_id", "attempt_no", "call_index"),
        Index("ix_plan_calls_prompt_sha", "prompt_sha"),
        Index("uq_plan_calls_reservation_token", "reservation_token", unique=True),
        # The usage replay sweep reads one time window of the ledger (v1211).
        Index("ix_plan_calls_started_at", "started_at"),
    )

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    # Stable local dispatch identity survives a lost COMMIT acknowledgement.
    # Nullable only for historical rows; never inferred from clinical content.
    reservation_token = Column(String(32), nullable=True)
    # No separate job_id index: ix_plan_calls_job_attempt_index leads with it (DB-5).
    job_id = Column(String(36), nullable=False)
    # The job this call belongs to, as a real reference (deferred to commit).
    # NULL for an evaluation run's `eval:<run_id>` key, which by design has no
    # job row (call_ledger.begin_evaluation), and for a call whose job was
    # deleted. Computed by the database.
    # ACCOUNTING OUTLIVES THE JOB (v1220, ROOT-LEDGER S6). v1150 cascaded the
    # job's deletion into this table so the prompt and response went with it;
    # every patient deletion therefore deleted the provider-call accounting too
    # (staging: 1659 of 1673 billed calls gone). Now the database trigger
    # detach_generation_accounting (BEFORE DELETE ON plan_generation_jobs)
    # erases the payload (request/response/observation JSON, prompt_sha),
    # stamps payload_erased_at and replaces job_id with `erased:<sha256 prefix>`
    # before the job goes; the reference itself is NO ACTION, so a job whose
    # calls were not detached cannot be deleted.
    generation_job_id = Column(
        String(36),
        ForeignKey(
            "plan_generation_jobs.id",
            name="plan_generation_calls_generation_job_id_fkey",
            deferrable=True,
            initially="DEFERRED",
        ),
        Computed(
            "CASE WHEN substr(job_id, 1, 5) = 'eval:' OR substr(job_id, 1, 7) = 'erased:' "
            "THEN NULL ELSE job_id END",
            persisted=True,
        ),
        nullable=True,
        index=True,
    )
    refresh_id = Column(String(32), ForeignKey("plan_presentation_refreshes.id", name="fk_plan_call_refresh", ondelete="SET NULL"), nullable=True, index=True)
    # When the job's deletion erased this row's clinical payload (v1220).
    payload_erased_at = Column(DateTime(timezone=True), nullable=True)
    attempt_no = Column(Integer, nullable=False, default=1, server_default=text("1"))
    stage = Column(String(40), nullable=False, default="unattributed")
    call_index = Column(Integer, nullable=False, default=0)
    provider = Column(String(20), nullable=True)
    model = Column(String(80), nullable=True)
    routing_tier = Column(String(16), nullable=True)
    reasoning_effort = Column(String(16), nullable=True)
    deadline_s = Column(Integer, nullable=True)
    max_output_tokens = Column(Integer, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    ended_at = Column(DateTime(timezone=True), nullable=True)
    # pending | completed | truncated (cut at its output ceiling, LLM_TRUNCATED)
    # | invalid_output (billed, but not a complete structured object) | timeout
    # | provider_error | cancelled | context_overflow | budget_refused
    # | claim_lost (the claim stopped being current before the wire; never sent)
    # | rejected_output (the pipeline refused a completed answer) | degenerate
    # (a streamed answer aborted by the degeneration watchdog)
    outcome = Column(
        String(16), nullable=False, default="pending", server_default=text("'pending'")
    )
    input_tokens = Column(Integer, nullable=True)
    cached_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    reasoning_tokens = Column(Integer, nullable=True)
    latency_ms = Column(Integer, nullable=True)
    estimated_cost_usd = Column(Numeric(10, 6), nullable=True)
    error_class = Column(String(80), nullable=True)
    prompt_sha = Column(String(64), nullable=True)
    # Why this provider request was made (PHI-free): the logical call's purpose,
    # the paths that triggered a repair/recheck, or the failure a technical retry
    # follows. Every physical call must carry a demonstrable reason (v1144).
    call_reason = Column(String(300), nullable=True)
    # LM-21, OM-44, OM-46, C-C5 (v1160): plain, PHI-free accounting facts.
    # The logical call of the three-call contract (1 assess, 2 author, 3 verify,
    # its repair and recheck); NULL for a stage outside it.
    logical_call = Column(SmallInteger, nullable=True)
    # Outcome or error class of the earlier failed request of this stage that
    # this request retries; NULL for a first request.
    fallback_reason = Column(String(80), nullable=True)
    # The tier asked for ("default" when none was sent) and the tier the
    # provider reports serving.
    requested_service_tier = Column(String(16), nullable=True)
    served_service_tier = Column(String(16), nullable=True)
    # TRUE: the pipeline accepted the answer as its stage's result; FALSE: it
    # refused it (outcome rejected_output); NULL: no answer or no decision.
    result_consumed = Column(Boolean, nullable=True)
    request_json = Column(EncryptedJSON, nullable=True)
    response_json = Column(EncryptedJSON, nullable=True)
    provider_observation_json = Column(EncryptedJSON, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # D8: the build that wrote this row (app.core.runtime_identity, the one
    # source). NULL means the runtime was not given that identity.
    engine_commit = Column(String(40), nullable=True, default=lambda: _runtime_identity.engine_commit())
    image_id = Column(String(71), nullable=True, default=lambda: _runtime_identity.image_id())
