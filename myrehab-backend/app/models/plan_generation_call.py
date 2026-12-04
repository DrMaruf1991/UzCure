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

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, Numeric, String, text
from sqlalchemy.sql import func

from app.core.encryption import EncryptedJSON
from app.db.database import Base


class PlanGenerationCall(Base):
    __tablename__ = "plan_generation_calls"
    __table_args__ = (
        Index("ix_plan_calls_job_attempt_index", "job_id", "attempt_no", "call_index"),
        Index("ix_plan_calls_prompt_sha", "prompt_sha"),
        Index("uq_plan_calls_reservation_token", "reservation_token", unique=True),
    )

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    # Stable local dispatch identity survives a lost COMMIT acknowledgement.
    # Nullable only for historical rows; never inferred from clinical content.
    reservation_token = Column(String(32), nullable=True)
    job_id = Column(String(36), nullable=False, index=True)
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
    # pending | completed | truncated | timeout | provider_error | cancelled
    # | context_overflow | degenerate (a streamed answer aborted by the
    # degeneration watchdog; error_class DegenerateOutputError)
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
    request_json = Column(EncryptedJSON, nullable=True)
    response_json = Column(EncryptedJSON, nullable=True)
    provider_observation_json = Column(EncryptedJSON, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
